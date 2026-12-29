import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/env/env.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/episode.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/episode_provider.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

final _t0 = DateTime.utc(2026, 10, 20, 12);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    AnalyticsManager.resetForTesting();
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
  });

  tearDown(AnalyticsManager.resetForTesting);

  group('ConversationsV3Provider', () {
    ApiResult<ConversationsLiveRead> live() => ApiSuccess(
          ConversationsLiveRead.fromGeneratedWireJson({
            'v3': true,
            'conversation': null,
          }),
        );

    test(
      'the live poll pauses while backgrounded and reads once on resume',
      () {
        fakeAsync((async) {
          var foreground = true;
          var calls = 0;
          final provider = ConversationsV3Provider(
            foreground: () => foreground,
            uid: () => 'u1',
            fetchLive: () async {
              calls++;
              return live();
            },
          );
          provider.watch();
          async.flushMicrotasks();
          expect(calls, 1);
          expect(provider.polling, isTrue);

          foreground = false;
          provider.debugApplyPollForeground();
          expect(provider.polling, isFalse);
          async.elapse(ConversationsV3Provider.pollInterval * 3);
          expect(
            calls,
            1,
            reason: 'a locked screen must not re-read the live transcript',
          );

          foreground = true;
          provider.debugApplyPollForeground();
          async.flushMicrotasks();
          expect(calls, 2);
          expect(provider.polling, isTrue);
          provider.unwatch();
          expect(provider.polling, isFalse);
          provider.dispose();
          async.flushTimers();
        });
      },
    );

    test(
      'overlapping live refreshes share one GET and a background refresh waits for resume',
      () async {
        var foreground = true;
        var calls = 0;
        final gate = Completer<ApiResult<ConversationsLiveRead>>();
        final provider = ConversationsV3Provider(
          foreground: () => foreground,
          uid: () => 'u1',
          fetchLive: () {
            calls++;
            return gate.future;
          },
        );
        addTearDown(provider.dispose);

        final first = provider.refresh();
        final second = provider.refresh();
        expect(calls, 1);
        gate.complete(live());
        await Future.wait([first, second]);
        expect(calls, 1);

        foreground = false;
        await provider.refresh();
        expect(calls, 1);
        foreground = true;
        provider.debugApplyPollForeground();
        await Future<void>.delayed(Duration.zero);
        expect(calls, 2);
      },
    );
  });

  group('EpisodeProvider', () {
    test(
      'the live poll pauses while backgrounded and reads once on resume',
      () {
        fakeAsync((async) {
          var foreground = true;
          var calls = 0;
          final provider = EpisodeProvider(
            foreground: () => foreground,
            fetchLive: () async {
              calls++;
              return const ApiSuccess(EpisodeRead(enabled: true));
            },
          );
          provider.watch();
          async.flushMicrotasks();
          expect(calls, 1);

          foreground = false;
          provider.debugApplyPollForeground();
          async.elapse(EpisodeProvider.pendingPollInterval * 4);
          expect(calls, 1);

          foreground = true;
          provider.debugApplyPollForeground();
          async.flushMicrotasks();
          expect(calls, 2);
          provider.unwatch();
          async.elapse(EpisodeProvider.pollInterval);
          expect(calls, 2);
          provider.dispose();
          async.flushTimers();
        });
      },
    );

    test('overlapping live refreshes share one GET', () async {
      var calls = 0;
      final gate = Completer<ApiResult<EpisodeRead>>();
      final provider = EpisodeProvider(
        fetchLive: () {
          calls++;
          return gate.future;
        },
      );
      addTearDown(provider.dispose);
      final first = provider.refreshLive();
      final second = provider.refreshLive();
      expect(calls, 1);
      gate.complete(const ApiSuccess(EpisodeRead(enabled: true)));
      await Future.wait([first, second]);
      expect(calls, 1);
    });

    test(
      'a home hold does not read while backgrounded and reads once on resume',
      () {
        fakeAsync((async) {
          var foreground = true;
          var reads = 0;
          final waiting = Episode(
            id: 'ep1',
            live: false,
            startedAt: _t0,
            lastActivityAt: _t0,
            closedAt: _t0,
            conversationIds: const ['a', 'b'],
          );
          final provider = EpisodeProvider(
            foreground: () => foreground,
            clock: () => _t0,
            fetchPage: (from, to, {cursor}) async {
              reads++;
              return ApiSuccess(
                EpisodePageRead(enabled: true, episodes: [waiting]),
              );
            },
          )..debugSetLive(null);
          unawaited(provider.refreshHome(_t0, _t0));
          async.flushMicrotasks();
          expect(reads, 1);

          foreground = false;
          provider.debugApplyPollForeground();
          async.elapse(EpisodeProvider.pollInterval * 3);
          expect(
            reads,
            1,
            reason: 'the hold timer must not wake the radio while Home is covered',
          );

          foreground = true;
          provider.debugApplyPollForeground();
          async.flushMicrotasks();
          expect(reads, 2);
          provider.dispose();
          async.flushTimers();
        });
      },
    );
  });

  group('ConversationProvider', () {
    test(
      'the processing poll pauses while backgrounded and refreshes once on resume',
      () {
        fakeAsync((async) {
          var foreground = true;
          var calls = 0;
          final provider = ConversationProvider(
            foreground: () => foreground,
            conversationListFetcher: () async {
              calls++;
              return (items: <ServerConversation>[], ok: true);
            },
            conversationLifecycleFetcher: (_) async => (
              item: _conversation('real', status: ConversationStatus.completed),
              ok: true,
            ),
            isSignedIn: () => true,
          );
          provider.addProcessingConversation(
            _conversation('real', status: ConversationStatus.processing),
          );
          foreground = false;
          provider.debugApplyPollForeground();
          async.elapse(const Duration(seconds: 20));
          expect(calls, 0);

          foreground = true;
          provider.debugApplyPollForeground();
          async.flushMicrotasks();
          expect(calls, 1);
          provider.dispose();
          async.flushTimers();
        });
      },
    );

    test('overlapping recent list refreshes share one GET', () async {
      final gate = Completer<({List<ServerConversation> items, bool ok})>();
      var calls = 0;
      final provider = ConversationProvider(
        conversationListFetcher: () {
          calls++;
          return gate.future;
        },
        isSignedIn: () => true,
      );
      addTearDown(provider.dispose);
      final since = DateTime.utc(2026, 12, 5);
      final first = provider.refreshRecentConversations(since);
      final second = provider.refreshRecentConversations(since);
      expect(calls, 1);
      gate.complete((items: <ServerConversation>[], ok: true));
      await Future.wait([first, second]);
      expect(calls, 1);
    });

    test('only an answered read that reaches back far enough speaks for a closed conversation', () async {
      var ok = false;
      var items = <ServerConversation>[];
      final provider = ConversationProvider(
        conversationListFetcher: () async => (items: items, ok: ok),
        isSignedIn: () => true,
      );
      addTearDown(provider.dispose);
      final opened = DateTime.utc(2026, 12, 5, 9);
      final row = ServerConversation(id: 'closed', createdAt: opened, structured: Structured('', ''));
      bool answered(DateTime closedAt) => provider.listAnsweredFor(row, since: closedAt);
      final closedAt = DateTime.now();
      await provider.refreshRecentConversations(opened.subtract(const Duration(minutes: 2)));
      expect(answered(closedAt), isFalse, reason: 'the read failed');
      ok = true;
      await provider.refreshRecentConversations(opened.add(const Duration(minutes: 2)));
      expect(answered(closedAt), isFalse, reason: 'the read started after the conversation');
      await provider.refreshRecentConversations(opened.subtract(const Duration(minutes: 2)));
      expect(answered(closedAt), isTrue);
      final later = DateTime.now().add(const Duration(seconds: 1));
      expect(answered(later), isFalse, reason: 'it closed after the read');
      items = [row];
      await provider.refreshRecentConversations(opened.subtract(const Duration(minutes: 2)));
      expect(answered(later), isTrue, reason: 'the list has it');
    });

    test('a page with more rows after it speaks only down to its oldest row', () async {
      final opened = DateTime.utc(2026, 12, 5, 9);
      ServerConversation row(String id, int minutes) =>
          ServerConversation(id: id, createdAt: opened.add(Duration(minutes: minutes)), structured: Structured('', ''));
      var items = [for (var i = 1; i <= 50; i++) row('page-$i', i)];
      final provider = ConversationProvider(
        conversationListFetcher: () async => (items: items, ok: true),
        isSignedIn: () => true,
      );
      addTearDown(provider.dispose);
      final closedAt = DateTime.now();
      bool answered() => provider.listAnsweredFor(row('closed', 0), since: closedAt);
      await provider.fetchConversations();
      expect(answered(), isFalse);
      await provider.refreshRecentConversations(opened.subtract(const Duration(minutes: 2)));
      expect(answered(), isFalse);
      items = items.sublist(0, 49);
      await provider.refreshRecentConversations(opened.subtract(const Duration(minutes: 2)));
      expect(answered(), isTrue);
    });

    test('a full list read speaks for a closed conversation too', () async {
      final provider = ConversationProvider(
        conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
        isSignedIn: () => true,
      );
      addTearDown(provider.dispose);
      final row =
          ServerConversation(id: 'closed', createdAt: DateTime.utc(2026, 12, 3), structured: Structured('', ''));
      final closedAt = DateTime.now();
      expect(provider.listAnsweredFor(row, since: closedAt), isFalse);
      await provider.fetchConversations();
      expect(provider.listAnsweredFor(row, since: closedAt), isTrue);
    });
  });

  group('analytics delivery', () {
    test(
      'background holds registered events and resume delivers them',
      () async {
        final adapter = _FakeAnalyticsAdapter();
        AnalyticsManager.configure(adapter);
        await AnalyticsManager.init();
        await AnalyticsManager.flushPending(force: true);
        final baseline = adapter.events.length;

        AnalyticsManager.debugSetForeground(false);
        AnalyticsManager().track('Background One');
        AnalyticsManager().track('Background Two');
        AnalyticsManager().track('Background Three');
        await Future<void>.delayed(Duration.zero);

        expect(adapter.events, hasLength(baseline));
        expect(AnalyticsManager.queuedEventCountForTesting, 3);
        expect(AnalyticsManager.droppedEventCountForTesting, 0);

        AnalyticsManager.debugSetForeground(true);
        await Future<void>.delayed(Duration.zero);
        expect(AnalyticsManager.queuedEventCountForTesting, 0);
        expect(adapter.events.map((event) => event.name).skip(baseline), [
          'Background One',
          'Background Two',
          'Background Three',
        ]);
      },
    );

    test('a long background queue is delivered in full before any event is dropped', () async {
      final adapter = _FakeAnalyticsAdapter();
      AnalyticsManager.configure(adapter);
      await AnalyticsManager.init();
      await AnalyticsManager.flushPending(force: true);
      final baseline = adapter.events.length;

      AnalyticsManager.debugSetForeground(false);
      for (var i = 1; i < AnalyticsManager.backgroundFlushThreshold; i++) {
        AnalyticsManager().track('Background $i');
      }
      await Future<void>.delayed(Duration.zero);
      expect(adapter.events, hasLength(baseline));

      AnalyticsManager().track('Background last');
      await Future<void>.delayed(Duration.zero);
      expect(AnalyticsManager.queuedEventCountForTesting, 0);
      expect(adapter.events, hasLength(baseline + AnalyticsManager.backgroundFlushThreshold));
      expect(AnalyticsManager.droppedEventCountForTesting, 0);
    });

    test('leaving the app delivers once; later background events wait for the return', () async {
      final adapter = _FakeAnalyticsAdapter();
      AnalyticsManager.configure(adapter);
      await AnalyticsManager.init();
      await AnalyticsManager.flushPending(force: true);
      AnalyticsManager().track('Foreground');
      await Future<void>.delayed(Duration.zero);
      final binding = TestWidgetsFlutterBinding.instance;
      addTearDown(binding.resetInternalState);

      binding
        ..handleAppLifecycleStateChanged(AppLifecycleState.inactive)
        ..handleAppLifecycleStateChanged(AppLifecycleState.hidden);
      AnalyticsManager().track('Leaving');
      await Future<void>.delayed(Duration.zero);
      expect(adapter.events.map((event) => event.name), isNot(contains('Leaving')));
      binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      await Future<void>.delayed(Duration.zero);
      expect(adapter.events.last.name, 'Leaving');

      AnalyticsManager().track('Locked');
      await Future<void>.delayed(Duration.zero);
      expect(adapter.events.last.name, 'Leaving');
      binding
        ..handleAppLifecycleStateChanged(AppLifecycleState.hidden)
        ..handleAppLifecycleStateChanged(AppLifecycleState.inactive)
        ..handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await Future<void>.delayed(Duration.zero);
      expect(adapter.events.last.name, 'Locked');
    });
  });

  group('live conversation decode', () {
    setUp(() => Env.overrideApiBaseUrl('http://127.0.0.1/'));
    tearDown(Env.clearApiBaseUrlOverrideForTesting);

    test('a small live body stays on the caller isolate', () async {
      final before = offUiIsolateWorkerCompletions;
      final result = await getConversationsLive(
        send: (_) async => http.Response('{"v3":true,"conversation":null}', 200),
      );
      expect(result, isA<ApiSuccess<ConversationsLiveRead>>());
      expect((result as ApiSuccess<ConversationsLiveRead>).data.v3, isTrue);
      expect(result.data.conversation, isNull);
      expect(offUiIsolateWorkerCompletions, before);
    });

    test('a large live body is parsed off the UI isolate', () async {
      final before = offUiIsolateWorkerCompletions;
      final body = '{"v3":true,"conversation":null,"pad":"${'x' * 70000}"}';
      expect(
        body.length,
        greaterThanOrEqualTo(conversationsLiveBackgroundParseBytes),
      );
      final result = await getConversationsLive(
        send: (_) async => http.Response(body, 200),
      );
      expect(result, isA<ApiSuccess<ConversationsLiveRead>>());
      expect((result as ApiSuccess<ConversationsLiveRead>).data.v3, isTrue);
      expect(offUiIsolateWorkerCompletions, before + 1);
    });

    test('a live body that is not an object is a decode failure', () async {
      final result = await getConversationsLive(
        send: (_) async => http.Response('[1]', 200),
      );
      expect(result, isA<ApiFailure<ConversationsLiveRead>>());
      expect(
        (result as ApiFailure<ConversationsLiveRead>).problem.kind,
        ApiProblemKind.decode,
      );
    });
  });
}

ServerConversation _conversation(
  String id, {
  required ConversationStatus status,
}) =>
    ServerConversation(
      id: id,
      createdAt: DateTime.utc(2026),
      structured: Structured('Title', 'Overview'),
      status: status,
    );

class _FakeAnalyticsAdapter implements AnalyticsAdapter {
  final List<_Recorded> events = [];
  bool _initialized = false;

  @override
  bool get isInitialized => _initialized;

  @override
  Future<void> init() async {
    _initialized = true;
  }

  @override
  void identify({
    required String userId,
    Map<String, Object>? userProperties,
  }) {}

  @override
  void alias({required String newUserId}) {}

  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    events.add(_Recorded(eventName));
  }

  @override
  void setInteractionContext({String? screenName, required String target}) {}

  @override
  void registerSuperProperties(Map<String, Object> properties) {}

  @override
  void enable() {}

  @override
  void disable() {}

  @override
  void reset() {}
}

class _Recorded {
  _Recorded(this.name);
  final String name;
}
