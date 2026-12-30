import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/widgets/home_freshness_line.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';

class _FakeConnectivityProvider extends ChangeNotifier implements ConnectivityProvider {
  _FakeConnectivityProvider({bool connected = true}) : _connected = connected;

  bool _connected;

  @override
  bool get isConnected => _connected;

  @override
  bool get previousConnection => _connected;

  @override
  bool get isInitialized => true;

  void setConnected(bool value) {
    if (_connected == value) return;
    _connected = value;
    notifyListeners();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StubConversationApi extends ConversationApi {
  _StubConversationApi(this._handler) : super(baseUrl: 'http://127.0.0.1:1/');

  Future<ApiResult<List<ServerConversation>>> Function() _handler;

  set handler(Future<ApiResult<List<ServerConversation>>> Function() fn) => _handler = fn;

  @override
  Future<ApiResult<List<ServerConversation>>> list({
    int limit = 50,
    int offset = 0,
    String? cursor,
    String? homeMode,
    List<ConversationStatus> statuses = const [],
    bool includeDiscarded = true,
    DateTime? startDate,
    DateTime? endDate,
    String? folderId,
    bool? starred,
    bool acceptHomeListTranscriptEvidence = false,
    bool acceptVerifiedPrefix = false,
    bool dayCursor = false,
    Map<String, List<ServerConversation>> heldHomeEpisodes = const {},
    void Function(int storageCount)? onStorageCount,
    void Function(ConversationPageHeaders headers)? onPageHeaders,
  }) =>
      _handler();
}

ServerConversation _convo(String id, DateTime createdAt) => ServerConversation(
      id: id,
      createdAt: createdAt,
      startedAt: createdAt,
      finishedAt: createdAt.add(const Duration(minutes: 5)),
      structured: Structured('Note $id', 'Summary'),
      status: ConversationStatus.completed,
    );

Widget _wrap({
  required Widget child,
  ConnectivityProvider? connectivity,
}) {
  final app = MaterialApp(
    locale: const Locale('en'),
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    home: Scaffold(body: child),
  );
  if (connectivity == null) return app;
  return ChangeNotifierProvider<ConnectivityProvider>.value(value: connectivity, child: app);
}

void main() {
  group('HomeFreshnessLine widget', () {
    final now = DateTime(2026, 12, 29, 14, 46);
    final yesterdayEvening = DateTime(2026, 12, 28, 22, 28);
    final recent = DateTime(2026, 12, 29, 14, 15);

    testWidgets('stays hidden when cache is fresh and load succeeded', (tester) async {
      await withClock(Clock.fixed(now), () async {
        await tester.pumpWidget(
          _wrap(
            connectivity: _FakeConnectivityProvider(connected: true),
            child: HomeFreshnessLine(
              lastSyncedAt: recent,
              loadFailed: false,
              isLoading: false,
              onRefresh: () async {},
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.byKey(const Key('home_freshness_line')), findsNothing);
      });
    });

    testWidgets('does not flicker during fast initial load of a stale cache', (tester) async {
      await withClock(Clock.fixed(now), () async {
        final connectivity = _FakeConnectivityProvider(connected: true);
        await tester.pumpWidget(
          _wrap(
            connectivity: connectivity,
            child: HomeFreshnessLine(
              lastSyncedAt: yesterdayEvening,
              loadFailed: false,
              isLoading: true,
              onRefresh: () async {},
            ),
          ),
        );

        // Within the 2-second grace window: never appears.
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.byKey(const Key('home_freshness_line')), findsNothing);

        // Fast fetch completes and refreshes timestamp before grace expires.
        await tester.pumpWidget(
          _wrap(
            connectivity: connectivity,
            child: HomeFreshnessLine(
              lastSyncedAt: now,
              loadFailed: false,
              isLoading: false,
              onRefresh: () async {},
            ),
          ),
        );
        await tester.pump(const Duration(seconds: 3));
        expect(find.byKey(const Key('home_freshness_line')), findsNothing);
      });
    });

    testWidgets('appears smoothly after grace period if stale load hangs', (tester) async {
      await withClock(Clock.fixed(now), () async {
        await tester.pumpWidget(
          _wrap(
            connectivity: _FakeConnectivityProvider(connected: true),
            child: HomeFreshnessLine(
              lastSyncedAt: yesterdayEvening,
              loadFailed: false,
              isLoading: true,
              onRefresh: () async {},
            ),
          ),
        );

        await tester.pump(const Duration(milliseconds: 1900));
        expect(find.byKey(const Key('home_freshness_line')), findsNothing);

        await tester.pump(const Duration(milliseconds: 200));
        await tester.pumpAndSettle();
        expect(find.byKey(const Key('home_freshness_line')), findsOneWidget);
        expect(find.textContaining('Last updated Yesterday at 10:28'), findsOneWidget);
      });
    });

    testWidgets('shows Offline with timestamp immediately when refresh fails offline', (tester) async {
      await withClock(Clock.fixed(now), () async {
        await tester.pumpWidget(
          _wrap(
            connectivity: _FakeConnectivityProvider(connected: false),
            child: HomeFreshnessLine(
              lastSyncedAt: yesterdayEvening,
              loadFailed: true,
              isLoading: true, // even while background retry is active, stays visible
              onRefresh: () async {},
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.byKey(const Key('home_freshness_line')), findsOneWidget);
        expect(find.byIcon(Icons.cloud_off_rounded), findsOneWidget);
        expect(find.textContaining('Offline · Updated Yesterday at 10:28'), findsOneWidget);
      });
    });

    testWidgets('shows Could not refresh with timestamp when refresh fails while online', (tester) async {
      await withClock(Clock.fixed(now), () async {
        await tester.pumpWidget(
          _wrap(
            connectivity: _FakeConnectivityProvider(connected: true),
            child: HomeFreshnessLine(
              lastSyncedAt: recent,
              loadFailed: true,
              isLoading: false,
              onRefresh: () async {},
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.byKey(const Key('home_freshness_line')), findsOneWidget);
        expect(find.byIcon(Icons.sync_problem_rounded), findsOneWidget);
        expect(find.textContaining("Couldn't refresh · Updated 2:15"), findsOneWidget);
      });
    });

    testWidgets('falls back cleanly when load failed without a stored timestamp', (tester) async {
      await withClock(Clock.fixed(now), () async {
        final connectivity = _FakeConnectivityProvider(connected: false);
        await tester.pumpWidget(
          _wrap(
            connectivity: connectivity,
            child: HomeFreshnessLine(
              lastSyncedAt: null,
              loadFailed: true,
              isLoading: false,
              onRefresh: () async {},
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.text('Offline'), findsOneWidget);

        // Online without a stored timestamp stays quiet rather than showing a bare error notice.
        connectivity.setConnected(true);
        await tester.pumpAndSettle();
        expect(find.byKey(const Key('home_freshness_line')), findsNothing);
      });
    });

    testWidgets('tapping triggers onRefresh and shows a small spinner while retrying', (tester) async {
      await withClock(Clock.fixed(now), () async {
        final completer = Completer<void>();
        var calls = 0;

        await tester.pumpWidget(
          _wrap(
            connectivity: _FakeConnectivityProvider(connected: false),
            child: HomeFreshnessLine(
              lastSyncedAt: yesterdayEvening,
              loadFailed: true,
              isLoading: false,
              onRefresh: () {
                calls++;
                return completer.future;
              },
            ),
          ),
        );
        await tester.pumpAndSettle();

        await tester.tap(find.byKey(const Key('home_freshness_line')));
        await tester.pump();
        expect(calls, 1);
        expect(find.byType(OmiSpinner), findsOneWidget);

        // Meets 44pt minimum tap target (F4) and exposes semantic tap action for VoiceOver/TalkBack (F2).
        expect(tester.getSize(find.byKey(const Key('home_freshness_line'))).height,
            greaterThanOrEqualTo(kOmiMinTapTarget));
        final semantics = tester.getSemantics(find.byKey(const Key('home_freshness_line')));
        expect(semantics.getSemanticsData().hasAction(SemanticsAction.tap), isTrue);

        completer.complete();
        await tester.pumpAndSettle();
        expect(find.byType(OmiSpinner), findsNothing);
      });
    });
  });

  group('Cache timestamp persistence and ConversationProvider freshness state', () {
    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      SharedPreferencesUtil().uid = 'user-1';
    });

    test('cacheConversations persists updatedAt, preserves it on maintenance writes, and scopes by uid', () async {
      final prefs = SharedPreferencesUtil();
      final t1 = DateTime(2026, 12, 28, 22, 28);
      final t2 = DateTime(2026, 12, 29, 10, 0);

      await prefs.cacheConversations([_convo('c1', t1)], updatedAt: t1);
      expect(prefs.cachedConversationsUpdatedAt, t1);

      // Local maintenance write without updatedAt preserves the original sync timestamp.
      await withClock(Clock.fixed(t2), () async {
        await prefs.cacheConversations([_convo('c1', t1)]);
      });
      expect(prefs.cachedConversationsUpdatedAt, t1);

      // Another account cannot read user-1's cache timestamp.
      prefs.uid = 'user-2';
      expect(prefs.cachedConversationsUpdatedAt, isNull);

      // Maintenance write without updatedAt on a legacy cache (no prior timestamp) does not invent one (F3).
      await prefs.clear();
      prefs.uid = 'user-1';
      await withClock(Clock.fixed(t2), () async {
        await prefs.cacheConversations([_convo('c1', t1)]);
      });
      expect(prefs.cachedConversationsUpdatedAt, isNull);
    });

    test('ConversationProvider tracks cached timestamp, warm-resume failures, and recovery', () async {
      final cachedAt = DateTime(2026, 12, 28, 22, 28);
      final now = DateTime(2026, 12, 29, 14, 46);
      await SharedPreferencesUtil().cacheConversations([_convo('c1', cachedAt)], updatedAt: cachedAt);

      final api = _StubConversationApi(() async => const ApiFailure(ApiProblem(ApiProblemKind.transport)));
      final provider = ConversationProvider(
        conversationApi: api,
        isSignedIn: () => true,
        dailySummariesChecker: () async => false,
      );
      addTearDown(provider.dispose);

      await withClock(Clock.fixed(now), () async {
        // Cold start paints cache and seeds lastConversationsSyncedAt.
        final painted = await provider.showCachedConversations();
        expect(painted, isTrue);
        expect(provider.lastConversationsSyncedAt, cachedAt);
        expect(provider.hasRefreshFailure, isFalse);

        // Initial fetch fails offline: keeps cached timestamp and flags refresh failure.
        final initialOk = await provider.fetchConversations();
        expect(initialOk, isFalse);
        expect(provider.hasRefreshFailure, isTrue);
        expect(provider.lastConversationsSyncedAt, cachedAt);

        // Connection recovers: fetch succeeds, clears failure, updates timestamp.
        api.handler = () async => ApiSuccess([_convo('c2', now), _convo('c1', cachedAt)]);
        final recovered = await provider.fetchConversations();
        expect(recovered, isTrue);
        expect(provider.hasRefreshFailure, isFalse);
        expect(provider.lastConversationsSyncedAt, now);

        // Warm resume offline: forceRefreshConversations fails -> flags hasRefreshFailure while keeping lastSyncedAt.
        final later = now.add(const Duration(hours: 3));
        api.handler = () async => const ApiFailure(ApiProblem(ApiProblemKind.transport));
        await withClock(Clock.fixed(later), () async {
          await provider.forceRefreshConversations();
        });
        expect(provider.hasRefreshFailure, isTrue);
        expect(provider.lastConversationsSyncedAt, now);

        // Warm resume online: recovers, updates timestamp to `later`, and persists the new rows with that timestamp (F1).
        api.handler = () async => ApiSuccess([_convo('c3', later), _convo('c2', now)]);
        await withClock(Clock.fixed(later), () async {
          await provider.forceRefreshConversations();
        });
        expect(provider.hasRefreshFailure, isFalse);
        expect(provider.lastConversationsSyncedAt, later);

        // Allow queued cache persistence to complete, then verify disk holds both c3 and `later`.
        await Future<void>.delayed(const Duration(milliseconds: 50));
        expect(SharedPreferencesUtil().cachedConversationsUpdatedAt, later);
        expect(SharedPreferencesUtil().cachedConversations.map((c) => c.id), contains('c3'));
      });
    });
  });
}
