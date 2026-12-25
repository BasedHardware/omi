import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/services/integrations/apple_reminders_sync_service.dart';

void main() {
  test('confirmed external task updates and deletes reach the index', () async {
    var refreshes = 0;
    final removed = <String>[];
    await applyAppleReminderTaskMutations(
      updates: [
        {'id': 'edited', 'description': 'New title'}
      ],
      deleteIds: ['deleted', 'not-deleted'],
      syncBatch: (_) async => true,
      deleteTask: (id) async => id == 'deleted',
      refreshTaskIndex: () async {
        refreshes++;
      },
      removeFromIndex: (ids) async {
        removed.addAll(ids);
      },
    );
    expect(refreshes, 1);
    expect(removed, ['deleted']);
  });

  test('failed external writes leave the current index intact', () async {
    var refreshes = 0;
    final removed = <String>[];
    await applyAppleReminderTaskMutations(
      updates: [
        {'id': 'edited', 'description': 'Rejected'}
      ],
      deleteIds: ['failed-delete'],
      syncBatch: (_) async => false,
      deleteTask: (_) async => false,
      refreshTaskIndex: () async {
        refreshes++;
      },
      removeFromIndex: (ids) async {
        removed.addAll(ids);
      },
    );
    expect(refreshes, 0);
    expect(removed, isEmpty);
  });

  test('index refresh finishes before a confirmed delete can remove its id', () async {
    final refreshGate = Completer<void>();
    final order = <String>[];
    final sync = applyAppleReminderTaskMutations(
      updates: [
        {'id': 'edited', 'description': 'Changed'}
      ],
      deleteIds: ['deleted'],
      syncBatch: (_) async => true,
      deleteTask: (_) async {
        order.add('backend-delete');
        return true;
      },
      refreshTaskIndex: () async {
        order.add('refresh-start');
        await refreshGate.future;
        order.add('refresh-end');
      },
      removeFromIndex: (_) async => order.add('index-delete'),
    );
    await Future<void>.delayed(Duration.zero);
    expect(order, ['refresh-start']);
    refreshGate.complete();
    await sync;
    expect(order, ['refresh-start', 'refresh-end', 'backend-delete', 'index-delete']);
  });

  test('no task is deleted when none of the linked reminders can be found', () {
    expect(
      tasksWithDeletedReminder({
        'a': {'exists': false},
        'b': {'exists': false},
      }),
      isEmpty,
    );
  });

  test('a task whose reminder alone is gone is deleted', () {
    expect(
      tasksWithDeletedReminder({
        'a': {'exists': false},
        'b': {'exists': true},
      }),
      ['a'],
    );
  });

  test('an export the backend did not record is not counted, and its reminder is asked for by task', () async {
    const task = ActionItemWithMetadata(id: 'a', description: 'Buy milk', completed: false);
    final exported = <String>[];
    var recorded = false;
    Future<int> run() => exportPendingReminders(
          items: const [task],
          export: (item) async {
            exported.add(item.id);
            return 'reminder-of-${item.id}';
          },
          syncBatch: (receipts) async {
            expect(receipts.single['apple_reminder_id'], 'reminder-of-a');
            return recorded;
          },
        );
    expect(await run(), 0);
    recorded = true;
    expect(await run(), 1);
    expect(exported, ['a', 'a']);
  });
}
