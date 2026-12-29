// A late live response must defer recovery until the same account resumes.
import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/episode.dart';
import 'package:omi/providers/episode_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  final now = DateTime.utc(2026, 1, 1);

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  });
  tearDown(() => binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed));

  for (final changeOwner in [false, true]) {
    test('late A-to-B live response defers previous recovery; owner change=$changeOwner', () {
      fakeAsync((clock) {
        SharedPreferencesUtil().uid = 'owner-a';
        final a = Episode(
          id: 'episode-a',
          live: true,
          startedAt: now,
          lastActivityAt: now,
          title: 'Live A',
          conversationIds: const ['a1'],
        );
        final b = Episode(
          id: 'episode-b',
          live: true,
          startedAt: now.add(const Duration(minutes: 1)),
          lastActivityAt: now,
          title: 'Live B',
          conversationIds: const ['b1'],
        );
        final closedA = Episode(
          id: 'episode-a',
          live: false,
          startedAt: now,
          lastActivityAt: now,
          title: 'Final A',
          conversationIds: const ['a1'],
        );
        final late = Completer<ApiResult<EpisodeRead>>();
        final lookups = <String>[];
        var reads = 0;
        final provider = EpisodeProvider(
          clock: () => now,
          fetchLive: () {
            reads++;
            if (reads == 2) return late.future;
            return Future.value(ApiSuccess(EpisodeRead(enabled: true, episode: reads == 1 ? a : b)));
          },
          lookup: (id) async {
            lookups.add(id);
            return ApiSuccess(EpisodeRead(enabled: true, episode: closedA));
          },
        );
        try {
          provider.watch();
          clock.flushMicrotasks();
          expect(provider.live?.id, 'episode-a');
          clock.elapse(EpisodeProvider.pollInterval);
          expect(reads, 2);
          binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
          late.complete(ApiSuccess(EpisodeRead(enabled: true, episode: b)));
          clock.flushMicrotasks();
          expect(provider.live?.id, 'episode-b');
          expect(provider.previous?.title, 'Live A');
          clock.elapse(const Duration(minutes: 5));
          expect(lookups, isEmpty, reason: 'no new background lookup even after a late live response');
          if (changeOwner) SharedPreferencesUtil().uid = 'owner-b';
          binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
          clock.flushMicrotasks();
          if (changeOwner) {
            expect(lookups, isEmpty, reason: 'deferred old-account pointers must be discarded');
            expect(provider.previous, isNull);
          } else {
            expect(lookups, ['a1'], reason: 'resume must finish the closure skipped in background');
            expect(provider.previous?.title, 'Final A');
            expect(provider.previous?.live, isFalse);
            binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
            binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
            clock.elapse(EpisodeProvider.pollInterval * 3);
            expect(lookups, ['a1'], reason: 'one deferred closure is not a recurring polling lane');
          }
        } finally {
          provider.dispose();
        }
      });
    });
  }
}
