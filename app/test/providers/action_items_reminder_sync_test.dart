import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/schema/schema.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/services/notifications/action_item_notification_handler.dart';

/// Task reminders are scheduled on the device from the provider's confirmed writes and reads,
/// without waiting for a background push.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() => SharedPreferences.setMockInitialValues({}));

  final soon = DateTime.now().add(const Duration(minutes: 5));
  late List<ActionItemWithMetadata> synced;
  late List<String> cancelled;
  late Set<String> onPhone; // what the system holds, whoever set it
  late List<ActionItemWithMetadata> rows;
  var allowed = true;
  Completer<void>? scheduling;

  ActionItemsProvider provider() {
    synced = [];
    cancelled = [];
    onPhone = {};
    final p = ActionItemsProvider(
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
          ActionItemsResponse(actionItems: List.of(rows), hasMore: false),
      createActionItemRequest: ({
        required String description,
        DateTime? dueAt,
        String? conversationId,
        bool completed = false,
        String? idempotencyKey,
        String? workstreamId,
      }) async =>
          ActionItemWithMetadata(id: 'created', description: description, completed: completed, dueAt: dueAt),
      updateActionItemRequest: (id, {description, completed, dueAt}) async {
        final row = rows.firstWhere((r) => r.id == id);
        return row.copyWith(description: description ?? row.description, completed: completed ?? row.completed);
      },
      updateDueDateRequest: (id, {dueAt, clearDueAt = false}) async {
        final row = rows.firstWhere((r) => r.id == id);
        return ActionItemWithMetadata(id: id, description: row.description, completed: row.completed, dueAt: dueAt);
      },
      deleteActionItemRequest: (_) async => true,
      bulkDeleteActionItemsRequest: (ids) async => ids,
      taskReminders: TaskReminders(
        sync: (item) async {
          synced.add(item);
          await scheduling?.future;
          if (allowed) onPhone.add(item.id);
          return allowed;
        },
        cancel: (id) async {
          cancelled.add(id);
          onPhone.remove(id);
        },
        cancelPending: () async {
          onPhone.clear();
          return true;
        },
      ),
    );
    addTearDown(p.dispose);
    return p;
  }

  setUp(() {
    rows = [];
    allowed = true;
    scheduling = null;
  });

  test('creating a task due in five minutes schedules its reminder on the device', () async {
    final p = provider();
    await p.ensureLoaded();
    await p.createActionItem(description: 'Call the dentist', dueAt: soon);
    expect(synced.map((i) => (i.id, i.dueAt)), [('created', soon)]);
  });

  test('loading tasks schedules each one once; an unchanged refresh reschedules nothing', () async {
    rows = [
      ActionItemWithMetadata(id: 'a', description: 'A', completed: false, dueAt: soon),
      const ActionItemWithMetadata(id: 'b', description: 'B', completed: false),
    ];
    final p = provider();
    await p.ensureLoaded();
    expect(synced.map((i) => i.id), unorderedEquals(['a', 'b']));

    await p.fetchActionItems();
    expect(synced, hasLength(2));

    final later = soon.add(const Duration(hours: 2));
    rows = [rows[0].copyWith(dueAt: later), rows[1]];
    await p.fetchActionItems();
    expect(synced.map((i) => (i.id, i.dueAt)).last, ('a', later), reason: 'a web reschedule is picked up on refresh');
  });

  test('a reminder that could not be scheduled is retried on the next refresh', () async {
    rows = [ActionItemWithMetadata(id: 'a', description: 'A', completed: false, dueAt: soon)];
    allowed = false;
    final p = provider();
    await p.ensureLoaded();
    await pumpEventQueue();
    expect(synced, hasLength(1));

    allowed = true;
    await p.fetchActionItems();
    await pumpEventQueue();
    expect(synced, hasLength(2), reason: 'notifications were turned on since the last sync');

    await p.fetchActionItems();
    expect(synced, hasLength(2));
  });

  test('rescheduling, renaming and completing resync the reminder from the server row', () async {
    rows = [ActionItemWithMetadata(id: 'a', description: 'A', completed: false, dueAt: soon)];
    final p = provider();
    await p.ensureLoaded();
    synced.clear();

    final later = soon.add(const Duration(days: 1));
    expect(await p.updateActionItemDueDate(rows[0], later), isTrue);
    expect(synced.single.dueAt, later);

    rows = [rows[0].copyWith(dueAt: later)];
    expect(await p.updateActionItemDescription(rows[0], 'A, renamed'), isTrue);
    expect(synced.last.description, 'A, renamed');

    expect(await p.updateActionItemState(rows[0], true), isTrue);
    expect(synced.last.completed, isTrue, reason: 'a completed task syncs to no reminder');
  });

  test('deleting tasks cancels their reminders only after the server confirms', () async {
    rows = [
      ActionItemWithMetadata(id: 'a', description: 'A', completed: false, dueAt: soon),
      ActionItemWithMetadata(id: 'b', description: 'B', completed: false, dueAt: soon),
      ActionItemWithMetadata(id: 'c', description: 'C', completed: false, dueAt: soon),
    ];
    final p = provider();
    await p.ensureLoaded();

    expect(await p.deleteActionItem(rows[0]), isTrue);
    expect(cancelled, ['a']);

    p.stageDeleteActionItem(rows[1]);
    expect(cancelled, ['a'], reason: 'Undo is still possible');
    expect(await p.commitStagedDelete('b'), isTrue);
    expect(cancelled, ['a', 'b']);

    expect(await p.deleteActionItems([rows[2]]), isTrue);
    expect(cancelled, ['a', 'b', 'c']);
  });

  test('signing out cancels the reminders this account scheduled', () async {
    rows = [ActionItemWithMetadata(id: 'a', description: 'A', completed: false, dueAt: soon)];
    final p = provider();
    await p.ensureLoaded();
    p.clearUserData();
    expect(cancelled, ['a']);
  });

  test('signing out before the list loads cancels what an earlier run or a silent push set', () async {
    final p = provider();
    onPhone.addAll(['earlier-run', 'silent-push']);
    await p.clearUserData();
    expect(onPhone, isEmpty);
  });

  test('a reminder still being set when its account signs out does not stay', () async {
    rows = [ActionItemWithMetadata(id: 'a', description: 'A', completed: false, dueAt: soon)];
    scheduling = Completer();
    final p = provider();
    await p.ensureLoaded();
    await p.clearUserData();
    scheduling!.complete();
    await pumpEventQueue();
    expect(onPhone, isEmpty);
  });

  test('the same person signing in again gets their reminders back once the tasks load', () async {
    rows = [ActionItemWithMetadata(id: 'a', description: 'A', completed: false, dueAt: soon)];
    final p = provider();
    await p.ensureLoaded();
    await p.clearUserData();
    expect(onPhone, isEmpty);
    await p.ensureLoaded();
    await pumpEventQueue();
    expect(onPhone, {'a'});
  });
}
