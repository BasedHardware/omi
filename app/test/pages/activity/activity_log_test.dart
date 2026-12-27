import 'package:flutter/cupertino.dart' show CupertinoAlertDialog, CupertinoDialogAction;
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/activity/activity_log_page.dart';
import 'package:omi/pages/activity/change_batches.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';

import '../../helpers/home_fixture_env.dart';
import '../../support/local_day.dart';

/// No server pending work or attention items, and no I/O.
PendingWorkStore _noWork() => PendingWorkStore(
      loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
      loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
    );

/// Recordings on the phone that a refresh lists once they are [readable].
class _Recordings extends ChangeNotifier implements LocalRecordingsProvider {
  @override
  bool unavailable = false;
  bool readable = false;
  int refreshes = 0;

  @override
  final List<LocalRecording> recordings = const [];

  @override
  bool get hasOwnerUnknownAudio => false;

  @override
  Future<void> refresh() async {
    refreshes++;
    unavailable = !readable;
    notifyListeners();
  }

  @override
  Future<void> refreshExportAvailability() async {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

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
      insightsGainedUsed: 0,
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
  // batchChanges groups by the local calendar day (FC-host-tz-calendar-in-hermetic-tests), so
  // fixtures come from local calendar constructors, never from a wall-clock offset: "an hour ago"
  // is yesterday whenever the suite runs in the first hour after local midnight (CI runs in UTC),
  // which merged the two days into one batch and failed only on late runs.
  final now = DateTime.now();
  final today = localCalendarDay(now.year, now.month, now.day, 12);
  final earlierToday = localCalendarDay(now.year, now.month, now.day, 0);
  final yesterday = localCalendarDay(now.year, now.month, now.day - 1, 12);

  ReviewChange change(String id, {String editKind = 'dismiss_person', DateTime? at, bool undone = false}) =>
      ReviewChange(
        changeId: id,
        kind: ReviewChangeKind.updatePerson,
        editKind: editKind,
        title: 'Dismissed Person $id',
        createdAt: at ?? today,
        undone: undone,
      );

  group('batchChanges', () {
    test('one pass of the same kind on one day is one batch, newest batch first', () {
      final batches = batchChanges([
        change('a'),
        change('b'),
        change('c', at: yesterday),
        change('m', editKind: 'merge_memories', at: earlierToday),
      ]);
      expect(batches.map((b) => b.changes.length), [2, 1, 1]);
      expect(batches.first.section.name, 'people');
    });

    test('the day note counts people and other changes still in effect that day', () {
      final counts = dayChangeCounts([
        change('a'),
        change('b', undone: true),
        change('m', editKind: 'merge_memories'),
        change('old', at: yesterday),
      ], today);
      expect(counts.people, 1);
    });

    test('a transcript the user corrected is not a change Omi made', () {
      final edit = ReviewChange(
        changeId: 'user-edit',
        kind: ReviewChangeKind.other,
        editKind: 'transcript',
        title: 'Edit transcript',
        createdAt: earlierToday,
      );
      expect(madeByOmi(edit), isFalse);
      expect(batchChanges([edit]), isEmpty);
      expect(batchChanges([edit, change('a')]).single.changes.map((c) => c.changeId), ['a']);
      final counts = dayChangeCounts([edit], today);
      expect((counts.people, counts.other), (0, 0));
    });
  });

  group('ActivityLogPage', () {
    setUpAll(() => Env.init(HomeFixtureEnv()));

    Widget page({
      List<ReviewChange> changes = const [],
      ApiProblemKind? failure,
    }) =>
        ActivityLogPage(
          pendingWork: _noWork(),
          probeDreamReport: () async => false,
          loadChanges: ({cursor}) async => failure == null
              ? ApiSuccess(ReviewChangesPage(changes: changes))
              : ApiFailure<ReviewChangesPage>(ApiProblem(failure)),
        );

    testWidgets('lists one row per batch with Review and Undo, then All changes', (tester) async {
      final toggled = <String>[];
      await tester.pumpWidget(_app(ActivityLogPage(
        pendingWork: _noWork(),
        probeDreamReport: () async => false,
        loadChanges: ({cursor}) async =>
            ApiSuccess(ReviewChangesPage(changes: [change('a'), change('b'), change('c')])),
        setUndone: (id, {required undone}) async {
          toggled.add(id);
          return ApiSuccess(change(id, undone: undone));
        },
      )));
      await tester.pumpAndSettle();
      expect(find.text('Activity log'), findsOneWidget);
      expect(find.text('CHANGES OMI MADE'), findsOneWidget);
      expect(find.text('Tidied up 3 people'), findsOneWidget);
      expect(find.text('Review'), findsOneWidget);
      expect(find.byKey(const Key('activity_log_all_changes')), findsOneWidget);
      expect(find.text('PROCESSING HISTORY'), findsOneWidget);
      expect(find.byKey(const Key('activity_log_history_empty')), findsOneWidget);

      await tester.tap(find.text('Undo'));
      await tester.pumpAndSettle();
      expect(toggled, ['a', 'b', 'c']);
      expect(find.text('Undo'), findsNothing, reason: 'every change in the batch is undone');
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('a row previews the change itself, old text struck through, with its kind beneath', (tester) async {
      ReviewChange spelling(String id, String before, String after, DateTime at) => ReviewChange(
            changeId: id,
            kind: ReviewChangeKind.rename,
            editKind: 'spelling',
            title: 'Spelling',
            createdAt: at,
            diff: ReviewChangeDiff(before: before, after: after),
          );
      await tester.pumpWidget(_app(ActivityLogPage(
        pendingWork: _noWork(),
        probeDreamReport: () async => false,
        loadChanges: ({cursor}) async => ApiSuccess(ReviewChangesPage(changes: [
          spelling('s1', 'Zorbel', 'Zorbex', earlierToday),
          spelling('s2', 'Quandle', 'Quandel', earlierToday),
          spelling('s3', 'Mirrin', 'Mirren', earlierToday),
          ReviewChange(
            changeId: 'm1',
            kind: ReviewChangeKind.mergeMemories,
            editKind: 'memory',
            title: 'Memory updated',
            createdAt: yesterday,
            before: 'Prefers tea\nin the morning',
            after: 'Prefers green tea',
          ),
        ])),
      )));
      await tester.pumpAndSettle();
      final batch = find.byKey(ValueKey(
          'activity_log_preview_terms:${DateTime(earlierToday.year, earlierToday.month, earlierToday.day).toIso8601String()}'));
      expect(batch, findsOneWidget);
      Text part(Finder row, String key) =>
          tester.widget<Text>(find.descendant(of: row, matching: find.byKey(ValueKey(key))));
      expect(part(batch, 'activity_log_preview_before').data, 'Zorbel');
      expect(part(batch, 'activity_log_preview_before').style?.decoration, TextDecoration.lineThrough);
      expect(part(batch, 'activity_log_preview_before').maxLines, 1);
      expect(part(batch, 'activity_log_preview_after').data, 'Zorbex');
      expect(find.descendant(of: batch, matching: find.text('+2 more')), findsOneWidget);
      expect(find.textContaining('Fixed 3 spellings'), findsOneWidget, reason: 'the kind moves to the second line');

      final memory = find.byKey(ValueKey(
          'activity_log_preview_memories:${DateTime(yesterday.year, yesterday.month, yesterday.day).toIso8601String()}'));
      expect(part(memory, 'activity_log_preview_before').data, 'Prefers tea', reason: 'the first line only');
      expect(part(memory, 'activity_log_preview_after').data, 'Prefers green tea');
      expect(find.textContaining('Memory updated'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    test('changePreview flattens to one line and leaves out changes with no text', () {
      expect(changePreview(change('x')), isNull);
      final removed = changePreview(ReviewChange(
        changeId: 'r',
        kind: ReviewChangeKind.closeTask,
        editKind: 'retire_task',
        title: 'Task removed',
        createdAt: earlierToday,
        before: '  Call   the vendor  ',
        after: '',
      ));
      expect(removed?.before, 'Call the vendor');
      expect(removed?.after, '');
    });

    testWidgets('a pass larger than one page is read whole, so one Undo reverts all of it', (tester) async {
      final toggled = <String>[];
      final cursors = <String?>[];
      await tester.pumpWidget(_app(ActivityLogPage(
        pendingWork: _noWork(),
        probeDreamReport: () async => false,
        loadChanges: ({cursor}) async {
          cursors.add(cursor);
          return cursor == null
              ? ApiSuccess(ReviewChangesPage(changes: [change('a'), change('b')], nextCursor: 'b'))
              : ApiSuccess(ReviewChangesPage(changes: [change('c')]));
        },
        setUndone: (id, {required undone}) async {
          toggled.add(id);
          return ApiSuccess(change(id, undone: undone));
        },
      )));
      await tester.pumpAndSettle();
      expect(cursors, [null, 'b']);
      expect(find.text('Tidied up 3 people'), findsOneWidget);
      await tester.tap(find.text('Undo'));
      await tester.pumpAndSettle();
      expect(toggled, ['a', 'b', 'c']);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('a read that stops partway offers Review but no Undo for the day it stopped in', (tester) async {
      await tester.pumpWidget(_app(ActivityLogPage(
        pendingWork: _noWork(),
        probeDreamReport: () async => false,
        loadChanges: ({cursor}) async => cursor == null
            ? ApiSuccess(ReviewChangesPage(changes: [change('a'), change('b')], nextCursor: 'b'))
            : const ApiFailure<ReviewChangesPage>(ApiProblem(ApiProblemKind.transport)),
      )));
      await tester.pumpAndSettle();
      expect(find.text('Tidied up 2 people'), findsOneWidget);
      expect(find.text('Review'), findsOneWidget);
      expect(find.text('Undo'), findsNothing, reason: 'an Undo here would revert only part of the pass');
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('accounts outside Review show no changes section and no failure', (tester) async {
      await tester.pumpWidget(_app(page(failure: ApiProblemKind.notFound)));
      await tester.pumpAndSettle();
      expect(find.text('CHANGES OMI MADE'), findsNothing);
      expect(find.byKey(const ValueKey('search_partial_retry')), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('a real failure to load changes says so, with a retry', (tester) async {
      await tester.pumpWidget(_app(page(failure: ApiProblemKind.server)));
      await tester.pumpAndSettle();
      expect(find.text("Couldn't load all of your activity"), findsOneWidget);
      expect(find.text('PROCESSING HISTORY'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('recordings on the phone that cannot be read say so until they can', (tester) async {
      final recordings = _Recordings()..unavailable = true;
      await tester.pumpWidget(ChangeNotifierProvider<LocalRecordingsProvider>.value(
        value: recordings,
        child: _app(page()),
      ));
      await tester.pumpAndSettle();
      expect(find.text("Couldn't load all of your activity"), findsOneWidget);
      final before = recordings.refreshes;
      recordings.readable = true;
      await tester.tap(find.byKey(const ValueKey('search_partial_retry')));
      await tester.pumpAndSettle();
      expect(recordings.refreshes, before + 1);
      expect(find.text("Couldn't load all of your activity"), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets(
      'the Activity log lets the current owner confirm and retry their waiting recordings',
      (tester) async {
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
              ActivityLogPage(
                pendingWork: store,
                probeDreamReport: () async => false,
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
            of: find.text('Process'),
            matching: find.byWidgetPredicate((widget) => widget is TextButton || widget is CupertinoDialogAction),
          ),
        );
        expect(process, findsNothing);
        usage.debugSetSubscription(_backlogSubscription('waiting_choice'));
        await tester.pumpAndSettle();
        expect(
          process,
          findsOneWidget,
          reason: 'the action is reachable from Processing history',
        );
        expect(find.text('2 recordings waiting'), findsOneWidget);
        expect(find.text("About 15 minutes, 5% of this month's time."), findsOneWidget);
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
        expect(
          find.descendant(
            of: find.byWidgetPredicate((widget) => widget is AlertDialog || widget is CupertinoAlertDialog),
            matching: find.textContaining('About 30 minutes'),
          ),
          findsOneWidget,
        );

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
        child: _app(ActivityLogPage(
          pendingWork: store,
          probeDreamReport: () async => false,
          loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
        )),
      ));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('activity_failed_v3')), findsOneWidget);
      expect(find.byKey(const ValueKey('activity_failed_legacy')), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    for (final location in [
      'first page',
      'older page',
      'outside the Home folder filter',
      'outside the Home folder filter after a merge redirect',
    ]) {
      testWidgets('pulling the Activity log refreshes a recording from $location as its hold releases and it finishes',
          (tester) async {
        SharedPreferences.setMockInitialValues({'uid': 'fixture-user'});
        await SharedPreferencesUtil.init();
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
          child: ActivityLogPage(
            pendingWork: store,
            probeDreamReport: () async => false,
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
                createdAt: earlierToday,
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
  });
}
