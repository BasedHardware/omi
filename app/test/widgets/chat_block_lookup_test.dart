/// A chat card may say "No longer available" only when the server said so (404) or this phone
/// deleted the item. Anything else that went wrong offers another try or names the plan.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversation_open.dart';
import 'package:omi/backend/http/api/goals.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/chat_content_block.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/chat/widgets/content_blocks/chat_block_chrome.dart';
import 'package:omi/pages/chat/widgets/content_blocks/conversation_link_blocks.dart';
import 'package:omi/pages/chat/widgets/content_blocks/edit_receipt_block.dart';
import 'package:omi/pages/chat/widgets/content_blocks/goal_link_block.dart';
import 'package:omi/pages/chat/widgets/content_blocks/task_card_block.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

const _gone = 'No longer available';
const _cannotConnect = "Can't connect right now.";

ActionItemWithMetadata _task({bool completed = false}) =>
    ActionItemWithMetadata(id: 'task-1', description: 'Buy milk', completed: completed);

ApiFailure<ActionItemWithMetadata> _failure(ApiProblemKind kind) => ApiFailure(ApiProblem(kind));

Goal _goal() => Goal(
      id: 'goal-1',
      title: 'Run a marathon',
      goalType: 'numeric',
      targetValue: 10,
      currentValue: 2,
      minValue: 0,
      maxValue: 10,
      isActive: true,
      createdAt: DateTime(2026, 9),
      updatedAt: DateTime(2026, 9),
    );

void main() {
  setUp(() async {
    PlatformManager.initializeForLocalHarness();
    Env.overrideApiBaseUrl('http://127.0.0.1:9/');
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  Future<void> pump<T extends ChangeNotifier>(WidgetTester tester, T provider, Widget child) async {
    addTearDown(provider.dispose);
    await tester.pumpWidget(
      ChangeNotifierProvider<T>.value(
        value: provider,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Scaffold(body: child),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  group('task card', () {
    const toggle = Key('chat-block-taskCard-b-toggle');
    const block = TaskCardContentBlock(id: 'b', taskId: 'task-1');
    late List<ActionItemWithMetadata> listed;
    late List<(String, bool?)> writes;
    late bool deleteSucceeds;
    Completer<void>? holdWrite;

    ActionItemsProvider provider() => ActionItemsProvider(
          getActionItems: ({
            int limit = 100,
            int offset = 0,
            bool? completed,
            String? conversationId,
            DateTime? startDate,
            DateTime? endDate,
            DateTime? dueStartDate,
            DateTime? dueEndDate,
          }) async =>
              ActionItemsResponse(actionItems: listed),
          updateActionItemRequest: (id, {description, completed, dueAt}) async {
            writes.add((id, completed));
            await holdWrite?.future;
            return _task(completed: completed ?? false);
          },
          deleteActionItemRequest: (_) async => deleteSucceeds,
        );

    setUp(() {
      listed = [];
      writes = [];
      deleteSucceeds = true;
      holdWrite = null;
    });

    /// Deletes for good, then reads the full list, which ends the phone's own note of the deletion.
    Future<void> deleteAndReadList(WidgetTester tester, ActionItemsProvider tasks) async {
      tasks.stageDeleteActionItem(_task());
      await tester.pumpAndSettle();
      await tasks.commitStagedDelete('task-1');
      listed = [];
      await tasks.fetchActionItems();
      expect(tasks.isDeletePending('task-1'), isFalse);
    }

    for (final wasListed in [true, false]) {
      testWidgets('a deleted task (${wasListed ? 'listed' : 'read by id'}) stays gone after the list agreed',
          (tester) async {
        listed = [if (wasListed) _task()];
        final tasks = provider();
        final late = Completer<ApiResult<ActionItemWithMetadata>>();
        var deleted = false;
        await pump(tester, tasks,
            TaskCardBlock(block: block, fetchTask: (_) => deleted ? late.future : Future.value(ApiSuccess(_task()))));
        expect(find.byKey(toggle), findsOneWidget);

        deleted = true;
        await deleteAndReadList(tester, tasks);
        await tester.pump();
        await tester.pump();
        expect(find.text(_gone), findsOneWidget);
        expect(find.byKey(toggle), findsNothing);

        late.complete(_failure(ApiProblemKind.notFound));
        await tester.pumpAndSettle();
        expect(find.text(_gone), findsOneWidget);
      });
    }

    testWidgets('an answer from before the deletion does not bring the task back', (tester) async {
      final tasks = provider();
      final answers = [Completer<ApiResult<ActionItemWithMetadata>>(), Completer<ApiResult<ActionItemWithMetadata>>()];
      var asked = 0;
      addTearDown(tasks.dispose);
      await tester.pumpWidget(ChangeNotifierProvider<ActionItemsProvider>.value(
        value: tasks,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Scaffold(body: TaskCardBlock(block: block, fetchTask: (_) => answers[asked++].future)),
        ),
      ));
      await tester.pump(const Duration(milliseconds: 100));
      expect(asked, 1);

      tasks.stageDeleteActionItem(_task());
      await tester.pump();
      answers[0].complete(ApiSuccess(_task()));
      await tester.pump();
      await tasks.commitStagedDelete('task-1');
      await tasks.fetchActionItems();
      await tester.pump();
      expect(find.byKey(toggle), findsNothing);
      expect(find.text(_gone), findsOneWidget);
    });

    for (final during in [false, true]) {
      testWidgets('an edit receipt does not open a task deleted ${during ? 'while it is read' : 'before'}',
          (tester) async {
        final tasks = provider();
        var asked = 0;
        late BuildContext context;
        await pump(tester, tasks, Builder(builder: (c) {
          context = c;
          return const SizedBox();
        }));
        final receipt = ChatContentBlock.tryDecode({
          'type': 'editReceipt',
          'id': 'b',
          'receiptId': 'r',
          'targetKind': 'task',
          'action': 'renamed',
          'targetId': 'task-1',
          'summary': 'Renamed the task',
          'undoable': true,
        }) as EditReceiptContentBlock;
        if (!during) tasks.stageDeleteActionItem(_task());

        final lookup = await openEditReceiptTarget(context, receipt, fetchTask: (_) async {
          asked++;
          tasks.stageDeleteActionItem(_task());
          return ApiSuccess(_task());
        });

        expect(lookup, ChatBlockLookup.gone);
        expect(asked, during ? 1 : 0);
        await tester.pumpAndSettle();
        expect(find.byType(BottomSheet), findsNothing);
      });
    }

    testWidgets('a task read by id comes back when its deletion failed', (tester) async {
      deleteSucceeds = false;
      final tasks = provider();
      await pump(tester, tasks, TaskCardBlock(block: block, fetchTask: (_) async => ApiSuccess(_task())));
      tasks.stageDeleteActionItem(_task());
      await tester.pumpAndSettle();
      expect(find.text(_gone), findsOneWidget);

      await tasks.commitStagedDelete('task-1');
      await tester.pumpAndSettle();
      expect(find.byKey(toggle), findsOneWidget);
    });

    testWidgets('an answered tick does not reach the other task the card now shows', (tester) async {
      holdWrite = Completer<void>();
      final tasks = provider();
      Widget card(String id) => TaskCardBlock(
            block: TaskCardContentBlock(id: 'b', taskId: id),
            fetchTask: (id) async => ApiSuccess(ActionItemWithMetadata(id: id, description: id, completed: false)),
          );
      final shown = ValueNotifier('task-1');
      addTearDown(shown.dispose);
      await pump(
          tester, tasks, ValueListenableBuilder<String>(valueListenable: shown, builder: (_, id, __) => card(id)));
      await tester.tap(find.byKey(toggle));
      await tester.pump();

      shown.value = 'task-2';
      await tester.pumpAndSettle();
      holdWrite!.complete();
      await tester.pumpAndSettle();
      expect(find.text('task-2'), findsOneWidget);
      expect(find.byIcon(Icons.check_circle), findsNothing);
    });

    testWidgets('a task saved after the list loaded is read once by id and can be ticked off', (tester) async {
      final asked = <String>[];
      await pump(
        tester,
        provider(),
        TaskCardBlock(
          block: block,
          fetchTask: (id) async {
            asked.add(id);
            return ApiSuccess(_task());
          },
        ),
      );

      expect(find.text('Buy milk'), findsOneWidget);
      expect(find.text(_gone), findsNothing);
      await tester.tap(find.byKey(toggle));
      await tester.pumpAndSettle();

      expect(writes, [('task-1', true)]);
      expect(find.byIcon(Icons.check_circle), findsOneWidget);
      expect(asked, ['task-1']);
    });

    testWidgets('only a not-found answer says it is gone', (tester) async {
      await pump(
          tester, provider(), TaskCardBlock(block: block, fetchTask: (_) async => _failure(ApiProblemKind.notFound)));

      expect(find.text(_gone), findsOneWidget);
    });

    for (final kind in [ApiProblemKind.transport, ApiProblemKind.server, ApiProblemKind.authTransient]) {
      testWidgets('a failed read (${kind.name}) is one quiet line, and a tap on the card shows the task',
          (tester) async {
        final answers = <ApiResult<ActionItemWithMetadata>>[_failure(kind), ApiSuccess(_task())];
        await pump(tester, provider(), TaskCardBlock(block: block, fetchTask: (_) async => answers.removeAt(0)));

        expect(find.text(_gone), findsNothing);
        await tester.tap(find.text("Couldn't load this task"));
        await tester.pumpAndSettle();
        expect(find.text('Buy milk'), findsOneWidget);
      });
    }

    testWidgets('a locked task names the plan and offers no retry', (tester) async {
      await pump(tester, provider(),
          TaskCardBlock(block: block, fetchTask: (_) async => _failure(ApiProblemKind.paymentRequired)));

      expect(find.text('Upgrade to open this one.'), findsOneWidget);
      expect(find.text('Try Again'), findsNothing);
    });

    testWidgets('a task deleted on this phone goes at once, though the server still has it', (tester) async {
      listed = [_task()];
      final tasks = provider();
      await pump(tester, tasks, TaskCardBlock(block: block, fetchTask: (_) async => ApiSuccess(_task())));
      expect(find.byKey(toggle), findsOneWidget);

      tasks.stageDeleteActionItem(_task());
      await tester.pumpAndSettle();
      expect(find.text(_gone), findsOneWidget);

      await tasks.undoStagedDelete('task-1');
      await tester.pumpAndSettle();
      expect(find.byKey(toggle), findsOneWidget);
    });

    testWidgets('a task that leaves the list is checked with the server', (tester) async {
      listed = [_task()];
      final tasks = provider();
      var answer = ApiSuccess(_task()) as ApiResult<ActionItemWithMetadata>;
      await pump(tester, tasks, TaskCardBlock(block: block, fetchTask: (_) async => answer));

      listed = [];
      await tasks.fetchActionItems();
      await tester.pumpAndSettle();
      expect(find.byKey(toggle), findsOneWidget);

      listed = [_task()];
      await tasks.fetchActionItems();
      await tester.pumpAndSettle();
      answer = _failure(ApiProblemKind.notFound);
      listed = [];
      await tasks.fetchActionItems();
      await tester.pumpAndSettle();
      expect(find.text(_gone), findsOneWidget);
    });
  });

  group('goal card', () {
    const block = GoalLinkContentBlock(id: 'b', goalId: 'goal-1', summary: 'Run a marathon');
    const open = Key('chat-block-goalLink-b-open');

    Future<void> pumpGoals(WidgetTester tester, List<List<Goal>?> answers) async {
      final goals = GoalsProvider(goalsFetcher: () async => answers.length > 1 ? answers.removeAt(0) : answers.single);
      await goals.loadGoals();
      await pump(tester, goals, const GoalLinkBlock(block: block));
    }

    testWidgets('a goal made after the list loaded is found by reading the list again', (tester) async {
      await pumpGoals(tester, [
        [],
        [_goal()]
      ]);

      expect(find.byKey(open), findsOneWidget);
      expect(find.text(_gone), findsNothing);
    });

    testWidgets('a failed read keeps the goal on its card, and a tap reads again and opens it', (tester) async {
      await pumpGoals(tester, [
        null,
        null,
        [_goal()]
      ]);

      expect(find.text(_gone), findsNothing);
      expect(find.text('Run a marathon'), findsOneWidget);
      expect(find.text('Try Again'), findsNothing);
      await tester.tap(find.byKey(open));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('chat-block-goalLink-b-progress')), findsOneWidget);
    });

    testWidgets('a tap that still cannot read the goals says so and keeps the card', (tester) async {
      await pumpGoals(tester, [null]);

      await tester.tap(find.byKey(open));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.text(_cannotConnect), findsOneWidget);
      expect(find.text('Try Again'), findsOneWidget);
      expect(find.byKey(open), findsOneWidget);
    });

    testWidgets('a goal the list does not hold is gone', (tester) async {
      await pumpGoals(tester, [[]]);

      expect(find.text(_gone), findsOneWidget);
    });
  });

  group('conversation cards', () {
    for (final (name, build) in <(String, Widget Function(Future<ConversationOpen> Function(String)))>[
      (
        'captureLink',
        (open) => CaptureLinkBlock(
            block: const CaptureLinkContentBlock(id: 'b', conversationId: 'c-1', summary: 'Standup'),
            openConversation: open)
      ),
      (
        'conversationLink',
        (open) => ConversationLinkBlock(
            block: const ConversationLinkContentBlock(id: 'b', conversationId: 'c-1', summary: 'Standup'),
            openConversation: open)
      ),
    ]) {
      Future<void> tapOpen(WidgetTester tester, ConversationOpen answer) async {
        await pump(tester, ConversationProvider(isSignedIn: () => false), build((_) async => answer));
        await tester.tap(find.byKey(Key('chat-block-$name-b-open')));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
      }

      testWidgets('$name: an unreachable conversation keeps its card and offers Try Again', (tester) async {
        await tapOpen(tester, const ConversationOpenUnreachable());

        expect(find.text(_gone), findsNothing);
        expect(find.byKey(Key('chat-block-$name-b-open')), findsOneWidget);
        expect(find.text(_cannotConnect), findsOneWidget);
        expect(find.text('Try Again'), findsOneWidget);
      });

      testWidgets('$name: a locked conversation names the plan', (tester) async {
        await tapOpen(tester, const ConversationOpenLocked());

        expect(find.text(_gone), findsNothing);
        expect(find.text('Upgrade to open this one.'), findsOneWidget);
        expect(find.text('Try Again'), findsNothing);
      });

      testWidgets('$name: a conversation older than the plan shows explains itself', (tester) async {
        await tapOpen(tester, const ConversationOpenOlderThanPlan());

        expect(find.text(_gone), findsNothing);
        expect(find.text('Older than 30 days'), findsOneWidget);
        expect(find.text('Try Again'), findsNothing);
      });

      testWidgets('$name: a deleted conversation says so', (tester) async {
        await tapOpen(tester, const ConversationOpenGone());

        expect(find.byKey(Key('chat-block-$name-b-unavailable')), findsOneWidget);
      });
    }
  });
}
