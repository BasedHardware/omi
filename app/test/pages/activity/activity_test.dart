import 'package:flutter/cupertino.dart' show CupertinoAlertDialog, CupertinoDialogAction;
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/activity/activity_settings_row.dart';
import 'package:omi/pages/activity/activity_page.dart';
import 'package:omi/pages/activity/activity_seen.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';

import '../../helpers/home_fixture_env.dart';

/// An in-memory bell state starting at [stored] (0: never visited).
(ActivitySeen, int Function()) _seen(int stored) {
  var value = stored;
  return (ActivitySeen(read: () => value, write: (v) => value = v), () => value);
}

DailySummary _recap(String id, DateTime createdAt) => DailySummary(
      id: id,
      date: createdAt.toIso8601String().substring(0, 10),
      createdAt: createdAt,
      headline: 'Recap $id',
      overview: '',
      dayEmoji: '📊',
      stats: DayStats(totalConversations: 1, actionItemsCount: 0),
    );

/// No server pending work or attention items, and no I/O.
PendingWorkStore _noWork() => PendingWorkStore(
      loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
      loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
    );

Widget _app(Widget home) => MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: home,
    );

UserSubscriptionResponse _backlogSubscription(
  String state, {
  double hours = 0.25,
}) =>
    UserSubscriptionResponse(
      subscription: Subscription(
        plan: PlanType.unlimitedV2,
        status: SubscriptionStatus.active,
      ),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      processingBacklog: ProcessingBacklog(
        state: state,
        heldAudioCount: 2,
        heldAudioSeconds: 900,
        estimatedHours: hours,
        estimatedPercent: 5,
        exceedsRemaining: true,
      ),
    );

void main() {
  final yesterday = DateTime.now().subtract(const Duration(days: 1));
  final anHourAgo = DateTime.now().subtract(const Duration(hours: 1));

  group('ActivitySeen', () {
    test('first successful load on an install is the baseline, not news', () {
      final (seen, stored) = _seen(0);
      final now = DateTime.now();
      seen.observe([yesterday], now: now);
      expect(seen.hasNew.value, isFalse);
      expect(stored(), now.millisecondsSinceEpoch);
    });

    test('an empty first load still sets the baseline, so the first recap lights the bell', () {
      final (seen, _) = _seen(0);
      seen.observe(const [], now: anHourAgo);
      expect(seen.hasNew.value, isFalse);
      seen.observe([DateTime.now()]);
      expect(seen.hasNew.value, isTrue);
    });

    test('a recap newer than the last visit lights the bell; visiting clears it', () {
      final (seen, stored) = _seen(yesterday.millisecondsSinceEpoch);
      seen.observe([yesterday]);
      expect(seen.hasNew.value, isFalse);
      seen.observe([anHourAgo]);
      expect(seen.hasNew.value, isTrue);

      final now = DateTime.now();
      seen.markSeen(through: now);
      expect(seen.hasNew.value, isFalse);
      expect(stored(), now.millisecondsSinceEpoch);
      seen.observe([anHourAgo]);
      expect(seen.hasNew.value, isFalse);
    });
  });

  test('leaving Activity marks seen only through what it showed', () {
    final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
    final shown = DateTime.now().subtract(const Duration(minutes: 10));
    seen.observe([DateTime.now()]); // Home saw a recap after Activity last loaded.
    seen.markSeen(through: shown);
    expect(seen.hasNew.value, isTrue);
  });

  test('deleting the only unseen recap turns the bell off', () {
    final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
    seen.observe([anHourAgo, yesterday]);
    expect(seen.hasNew.value, isTrue);
    seen.observe([yesterday]);
    expect(seen.hasNew.value, isFalse);
  });

  test('a different signed-in account starts from its own watermark, never the last one\'s dot', () {
    final stores = <String, int>{'a': yesterday.millisecondsSinceEpoch, 'b': 0};
    var owner = 'a';
    final seen = ActivitySeen(owner: () => owner, read: () => stores[owner] ?? 0, write: (v) => stores[owner] = v);
    seen.observe([anHourAgo]);
    expect(seen.hasNew.value, isTrue);

    owner = 'b';
    seen.observe([yesterday]);
    expect(seen.hasNew.value, isFalse, reason: 'first load for account b is its baseline');
    owner = 'a';
    seen.observe([anHourAgo]);
    owner = 'b';
    expect(seen.describesCurrentOwner, isFalse, reason: 'a bell built for b hides a\'s dot before b loads');
    expect(stores['a'], yesterday.millisecondsSinceEpoch);
  });

  group('ActivitySettingsRow', () {
    testWidgets('is always there, with a dot only when something is new', (tester) async {
      final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
      await tester
          .pumpWidget(_app(Scaffold(body: Center(child: ActivitySettingsRow(pendingWork: _noWork(), seen: seen)))));
      expect(find.byKey(const ValueKey('settings_row_activity')), findsOneWidget);
      expect(find.byKey(const ValueKey('activity_unread_dot')), findsNothing);
      expect(find.bySemanticsLabel('Activity'), findsOneWidget);

      seen.observe([anHourAgo]);
      await tester.pump();
      expect(find.byKey(const ValueKey('activity_unread_dot')), findsOneWidget);
      expect(find.bySemanticsLabel('Activity, new items'), findsOneWidget);
    });

    testWidgets(
      'signals a server backlog only while there is a processing choice',
      (tester) async {
        final (seen, _) = _seen(0);
        final store = _noWork();
        final usage = UsageProvider()..debugSetSubscription(_backlogSubscription('capped'));
        addTearDown(store.dispose);
        addTearDown(usage.dispose);
        await tester.pumpWidget(
          ChangeNotifierProvider.value(
            value: usage,
            child: _app(
              Scaffold(
                body: ActivitySettingsRow(pendingWork: store, seen: seen),
              ),
            ),
          ),
        );
        final dot = find.byKey(const ValueKey('activity_attention_dot'));
        expect(dot, findsNothing);
        usage.debugSetSubscription(_backlogSubscription('waiting_choice'));
        await tester.pump();
        expect(dot, findsOneWidget);
        usage.debugSetSubscription(_backlogSubscription('processing'));
        await tester.pump();
        expect(dot, findsNothing);
      },
    );
  });

  group('ActivityPage', () {
    setUpAll(() => Env.init(HomeFixtureEnv()));

    testWidgets(
      'Activity lets the current owner confirm and retry their waiting recordings',
      (tester) async {
        final (seen, _) = _seen(0);
        final store = _noWork();
        final attempts = <String>[];
        final usage = UsageProvider(
          processBacklogRequest: ({required idempotencyKey}) async {
            attempts.add(idempotencyKey);
            if (attempts.length == 1) return null;
            return const ProcessingBacklog(
              state: 'processing',
              heldAudioCount: 2,
              heldAudioSeconds: 900,
            );
          },
        )..debugSetSubscription(_backlogSubscription('capped'));
        addTearDown(store.dispose);
        addTearDown(usage.dispose);
        await tester.pumpWidget(
          ChangeNotifierProvider.value(
            value: usage,
            child: _app(
              ActivityPage(
                pendingWork: store,
                seen: seen,
                probeDreamReport: () async => false,
                loadRecaps: () async => (items: <DailySummary>[], ok: true),
                loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        final process = find.byKey(const Key('processing_backlog_process'));
        final confirm = find.descendant(
          of: find.byWidgetPredicate((widget) => widget is AlertDialog || widget is CupertinoAlertDialog),
          matching: find.ancestor(
            of: find.text('Process waiting recordings'),
            matching: find.byWidgetPredicate((widget) => widget is TextButton || widget is CupertinoDialogAction),
          ),
        );
        expect(process, findsNothing);
        usage.debugSetSubscription(_backlogSubscription('waiting_choice'));
        await tester.pumpAndSettle();
        expect(
          process,
          findsOneWidget,
          reason: 'the action is reachable when Activity has no feed rows',
        );
        expect(attempts, isEmpty);

        await tester.tap(process);
        await tester.pumpAndSettle();
        expect(
          find.textContaining("We'll process the newest recordings first"),
          findsOneWidget,
        );
        await tester.tap(find.text('Not now'));
        await tester.pumpAndSettle();
        expect(attempts, isEmpty);
        expect(process, findsOneWidget);

        await tester.tap(process);
        await tester.pumpAndSettle();
        usage.clearUserData();
        usage.debugSetSubscription(_backlogSubscription('waiting_choice'));
        await tester.pump();
        await tester.tap(confirm);
        await tester.pumpAndSettle();
        expect(
          attempts,
          isEmpty,
          reason: 'a confirmation belongs to the account that opened it',
        );

        await tester.tap(process);
        await tester.pumpAndSettle();
        usage.debugSetSubscription(
          _backlogSubscription('waiting_choice', hours: 0.5),
        );
        await tester.pump();
        await tester.tap(confirm);
        await tester.pumpAndSettle();
        expect(
          attempts,
          isEmpty,
          reason: 'a changed estimate requires another confirmation',
        );
        expect(confirm, findsOneWidget);
        expect(find.textContaining('0.5'), findsOneWidget);

        usage.debugSetSubscription(
          _backlogSubscription('waiting_choice', hours: 0.501),
        );
        await tester.pump();
        await tester.tap(confirm);
        await tester.pumpAndSettle();
        expect(
          attempts,
          hasLength(1),
          reason: 'a refresh with the same displayed estimate keeps the confirmation',
        );
        expect(process, findsOneWidget);

        await tester.tap(find.text('Try Again'));
        await tester.pumpAndSettle();
        await tester.tap(confirm);
        await tester.pumpAndSettle();
        expect(
            attempts,
            [
              attempts.first,
              attempts.first,
            ],
            reason: 'retry reuses the failed request identity');
        expect(process, findsNothing);
        expect(
          find.text('Processing your waiting recordings…'),
          findsOneWidget,
        );
        usage.clearUserData();
        await tester.pumpWidget(const SizedBox());
      },
    );

    testWidgets('lists failed summaries from v3 and legacy conversation results', (tester) async {
      final (seen, _) = _seen(0);
      final store = _noWork();
      final conversations = ConversationProvider(isSignedIn: () => false)
        ..conversations = [
          for (final id in ['v3', 'legacy'])
            ServerConversation.fromJson({
              'id': id,
              'created_at': '2026-11-23T10:00:00Z',
              'started_at': '2026-11-23T10:00:00Z',
              'finished_at': '2026-11-23T10:12:00Z',
              'source': 'omi',
              'kind': 'conversation',
              'transcript_segments': const [],
              'status': id == 'v3' ? 'completed' : 'failed',
              'structured': {'title': 'Synthetic summary', 'overview': '', 'emoji': '📝'},
              if (id == 'v3') 'tile_state': 'failed',
            }),
        ];
      final v3 = ConversationsV3Provider(uid: () => 'u1', cached: 'u1:1');
      addTearDown(conversations.dispose);
      addTearDown(v3.dispose);
      addTearDown(store.dispose);
      await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider.value(value: conversations),
          ChangeNotifierProvider.value(value: v3),
        ],
        child: _app(ActivityPage(
          pendingWork: store,
          seen: seen,
          probeDreamReport: () async => false,
          loadRecaps: () async => (items: <DailySummary>[], ok: true),
          loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
        )),
      ));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('activity_failed_v3')), findsOneWidget);
      expect(find.byKey(const ValueKey('activity_failed_legacy')), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('a failed recap load leaves an unseen recap unseen', (tester) async {
      final (seen, stored) = _seen(yesterday.millisecondsSinceEpoch);
      seen.observe([anHourAgo]);
      await tester.pumpWidget(_app(ActivityPage(
        pendingWork: _noWork(),
        seen: seen,
        probeDreamReport: () async => false,
        loadRecaps: () async => (items: <DailySummary>[], ok: false),
        loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
      )));
      await tester.pumpAndSettle();
      await tester.pumpWidget(const SizedBox());
      expect(stored(), yesterday.millisecondsSinceEpoch);
      expect(seen.hasNew.value, isTrue);
    });

    Widget page(ActivitySeen seen, {bool changesOk = true, ApiProblemKind failure = ApiProblemKind.notFound}) =>
        ActivityPage(
          pendingWork: _noWork(),
          seen: seen,
          probeDreamReport: () async => false,
          loadRecaps: () async => (items: [_recap('new', anHourAgo), _recap('old', yesterday)], ok: true),
          loadChanges: ({cursor}) async => changesOk
              ? ApiSuccess(ReviewChangesPage(changes: [
                  ReviewChange(
                    changeId: 'c1',
                    kind: ReviewChangeKind.mergeMemories,
                    title: 'Merged two memories',
                    createdAt: DateTime.now().subtract(const Duration(minutes: 30)),
                  ),
                ]))
              : ApiFailure<ReviewChangesPage>(ApiProblem(failure)),
        );

    testWidgets('lists recaps and changes newest first, dots only the recap new since the last visit', (tester) async {
      final (seen, stored) = _seen(DateTime.now().subtract(const Duration(hours: 3)).millisecondsSinceEpoch);
      await tester.pumpWidget(_app(page(seen)));
      await tester.pumpAndSettle();

      final change = tester.getTopLeft(find.text('Merged two memories')).dy;
      final fresh = tester.getTopLeft(find.text('Recap new')).dy;
      final old = tester.getTopLeft(find.text('Recap old')).dy;
      expect(change, lessThan(fresh));
      expect(fresh, lessThan(old));
      expect(find.byKey(const Key('activity_new_dot')), findsOneWidget);
      expect(find.byKey(const Key('activity_recent_changes')), findsOneWidget);

      // Opening it marked everything seen: the bell is dark, with no "mark all read" anywhere.
      expect(seen.hasNew.value, isFalse);
      expect(stored(), greaterThanOrEqualTo(anHourAgo.millisecondsSinceEpoch));
      expect(find.textContaining('Mark'), findsNothing);
    });

    testWidgets('still shows recaps when changes are unavailable for the account', (tester) async {
      final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
      await tester.pumpWidget(_app(page(seen, changesOk: false)));
      await tester.pumpAndSettle();
      expect(find.text('Recap new'), findsOneWidget);
      expect(find.byKey(const Key('activity_recent_changes')), findsNothing);
    });

    testWidgets('a real failure of one source shows what loaded, with a retry', (tester) async {
      final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
      await tester.pumpWidget(_app(page(seen, changesOk: false, failure: ApiProblemKind.server)));
      await tester.pumpAndSettle();
      expect(find.text('Recap new'), findsOneWidget);
      expect(find.byKey(const ValueKey('search_partial_retry')), findsOneWidget);
    });

    testWidgets('rows stay activatable for screen readers', (tester) async {
      final handle = tester.ensureSemantics();
      final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
      await tester.pumpWidget(_app(page(seen)));
      await tester.pumpAndSettle();
      final node = tester.getSemantics(find.byKey(const ValueKey('activity_recap_new')));
      expect(node.label, startsWith('Recap new, '));
      expect(node.label, endsWith(', New'));
      expect(tester.getSemantics(find.byKey(const ValueKey('activity_recap_old'))).label, isNot(endsWith(', New')));
      expect(node.getSemanticsData().hasAction(SemanticsAction.tap), isTrue);
      handle.dispose();
    });

    testWidgets('a refresh where one source fails keeps that source\'s rows', (tester) async {
      final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
      var recapsOk = true;
      await tester.pumpWidget(_app(ActivityPage(
        pendingWork: _noWork(),
        seen: seen,
        probeDreamReport: () async => false,
        loadRecaps: () async => (items: recapsOk ? [_recap('kept', anHourAgo)] : <DailySummary>[], ok: recapsOk),
        loadChanges: ({cursor}) async => ApiSuccess(ReviewChangesPage(changes: [
          ReviewChange(
              changeId: 'c1', kind: ReviewChangeKind.rename, title: 'Renamed a person', createdAt: DateTime.now()),
        ])),
      )));
      await tester.pumpAndSettle();
      expect(find.text('Recap kept'), findsOneWidget);

      recapsOk = false;
      await tester.drag(find.byType(ListView), const Offset(0, 300));
      await tester.pumpAndSettle();
      expect(find.text('Recap kept'), findsOneWidget);
      expect(find.text("Couldn't load all of your activity"), findsOneWidget);
    });

    for (final location in [
      'first page',
      'older page',
      'outside the Home folder filter',
      'outside the Home folder filter after a merge redirect',
    ]) {
      testWidgets('pulling Activity refreshes a recording from $location as its hold releases and it finishes',
          (tester) async {
        SharedPreferences.setMockInitialValues({'uid': 'fixture-user'});
        await SharedPreferencesUtil.init();
        final (seen, _) = _seen(0);
        const recordingId = 'held-release';
        final redirected = location.endsWith('merge redirect');
        final completedId = redirected ? 'surviving-recording' : recordingId;
        final held = ServerConversation(
          id: recordingId,
          createdAt: yesterday,
          structured: Structured('', ''),
          status: ConversationStatus.completed,
          homeStep: 'failed',
          transcriptionAdmission: 'allowance_held',
        );
        var current = held;
        var pageReads = 0;
        var detailReads = 0;
        var detailOk = true;
        List<ServerConversation>? firstPage;
        final provider = ConversationProvider(
          conversationListFetcher: () async {
            pageReads++;
            return (items: firstPage ?? [current], ok: true);
          },
          conversationLifecycleFetcher: (id) async {
            expect(id, recordingId);
            detailReads++;
            return (item: detailOk ? current : null, ok: detailOk);
          },
          isSignedIn: () => true,
        );
        final store = PendingWorkStore(
          loadPending: () async => const ApiSuccess(
            PendingWorkSnapshot(enabled: true, items: [], attentionUnseenCount: 0, homeProcessingToday: true),
          ),
          loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
        );
        addTearDown(provider.dispose);
        addTearDown(store.dispose);
        await provider.forceRefreshConversations();

        await tester.pumpWidget(_app(ChangeNotifierProvider.value(
          value: provider,
          child: ActivityPage(
            pendingWork: store,
            seen: seen,
            probeDreamReport: () async => false,
            loadRecaps: () async => (items: [_recap('kept', anHourAgo)], ok: true),
            loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
          ),
        )));
        await tester.pumpAndSettle();
        final heldRow = find.byKey(const Key('activity_held_$recordingId'));
        final processingRow = find.byKey(const Key('activity_processing_$recordingId'));
        expect(heldRow, findsOneWidget);
        expect(processingRow, findsNothing);
        expect(pageReads, 1);

        if (location != 'first page') {
          if (location.startsWith('outside the Home folder filter')) provider.selectedFolderId = 'newer-folder';
          firstPage = [
            for (var i = 0; i < 50; i++)
              ServerConversation(
                id: 'newer-$i',
                createdAt: anHourAgo,
                structured: Structured('Newer recording $i', 'Summary.'),
                status: ConversationStatus.completed,
                folderId: 'newer-folder',
                homeStep: 'ready',
              ),
          ];
          detailOk = false;
          await tester.drag(find.byType(ListView), const Offset(0, 300));
          await tester.pumpAndSettle();
          expect(heldRow, findsOneWidget);
          expect(processingRow, findsNothing);
          detailOk = true;
        }

        current = ServerConversation(
          id: recordingId,
          createdAt: yesterday,
          structured: Structured('', ''),
          status: ConversationStatus.processing,
          homeStep: 'transcribing',
          transcriptionAdmission: 'processing',
        );
        await tester.drag(find.byType(ListView), const Offset(0, 300));
        await tester.pumpAndSettle();
        expect(pageReads, location == 'first page' ? 2 : 3);
        expect(detailReads, location == 'first page' ? 1 : 2);
        expect(heldRow, findsNothing);
        expect(processingRow, findsOneWidget);

        current = ServerConversation(
          id: completedId,
          createdAt: yesterday,
          structured: Structured('Finished recording', 'A saved summary.'),
          status: ConversationStatus.completed,
          folderId: redirected ? 'newer-folder' : null,
          homeStep: 'ready',
        );
        await tester.drag(find.byType(ListView), const Offset(0, 300));
        await tester.pumpAndSettle();
        expect(pageReads, location == 'first page' ? 3 : 4);
        expect(detailReads, location == 'first page' ? 2 : 3);
        expect(heldRow, findsNothing);
        expect(processingRow, findsNothing);
        expect(
            provider.conversations.singleWhere((row) => row.id == completedId).structured.title, 'Finished recording');
        if (redirected) expect(provider.conversations.any((row) => row.id == recordingId), isFalse);
        await tester.pumpWidget(const SizedBox());
      });
    }

    testWidgets('says so when there is nothing yet', (tester) async {
      final (seen, _) = _seen(0);
      await tester.pumpWidget(_app(ActivityPage(
        pendingWork: _noWork(),
        seen: seen,
        probeDreamReport: () async => false,
        loadRecaps: () async => (items: <DailySummary>[], ok: true),
        loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
      )));
      await tester.pumpAndSettle();
      expect(find.text('No activity yet'), findsOneWidget);
    });

    testWidgets('a recap stamped ahead of the phone clock is seen once shown', (tester) async {
      final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
      final ahead = DateTime.now().add(const Duration(minutes: 10));
      await tester.pumpWidget(_app(ActivityPage(
        pendingWork: _noWork(),
        seen: seen,
        probeDreamReport: () async => false,
        loadRecaps: () async => (items: [_recap('ahead', ahead)], ok: true),
        loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
      )));
      await tester.pumpAndSettle();
      expect(find.text('Recap ahead'), findsOneWidget);
      expect(seen.hasNew.value, isFalse);
    });

    test('a recap without a server creation time never lights the bell', () {
      final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
      final unstamped = DailySummary(
        id: 'legacy',
        date: '2026-10-15',
        createdAt: DateTime.now(),
        createdAtKnown: false,
        headline: 'Recap legacy',
        overview: '',
        dayEmoji: '📊',
        stats: DayStats(totalConversations: 1, actionItemsCount: 0),
      );
      seen.observe(ActivitySeen.recapArrivals([unstamped]));
      expect(seen.hasNew.value, isFalse);
      seen.observe(ActivitySeen.recapArrivals([unstamped, _recap('real', anHourAgo)]));
      expect(seen.hasNew.value, isTrue);
    });

    testWidgets('an empty feed still pulls to refresh', (tester) async {
      final (seen, _) = _seen(yesterday.millisecondsSinceEpoch);
      var recaps = <DailySummary>[];
      await tester.pumpWidget(_app(ActivityPage(
        pendingWork: _noWork(),
        seen: seen,
        probeDreamReport: () async => false,
        loadRecaps: () async => (items: recaps, ok: true),
        loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
      )));
      await tester.pumpAndSettle();
      expect(find.text('No activity yet'), findsOneWidget);

      recaps = [_recap('arrived', anHourAgo)];
      await tester.drag(find.text('No activity yet'), const Offset(0, 300));
      await tester.pumpAndSettle();
      expect(find.text('Recap arrived'), findsOneWidget);
    });
  });
}
