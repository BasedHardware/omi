import 'package:awesome_notifications/awesome_notifications_platform_interface.dart';
import 'package:flutter/services.dart';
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
  late List<ActionItemWithMetadata> rows;
  late Set<String> scheduled;
  late bool hasMore;
  late bool offline;
  late int reads;
  Future<void> Function()? whileReading;
  var allowed = true;

  ActionItemsProvider provider({TaskReminders? reminders}) {
    synced = [];
    cancelled = [];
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
      }) async {
        reads++;
        final answer = rows.where((r) => dueStartDate == null || (r.dueAt?.isAfter(dueStartDate) ?? false)).toList();
        await whileReading?.call();
        return offline ? null : ActionItemsResponse(actionItems: answer, hasMore: hasMore);
      },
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
      taskReminders: reminders ??
          TaskReminders(
            sync: (item) async {
              synced.add(item);
              return allowed;
            },
            cancel: (id) async => cancelled.add(id),
            scheduled: () async => Set.of(scheduled),
          ),
    );
    addTearDown(p.dispose);
    return p;
  }

  setUp(() {
    rows = [];
    scheduled = {};
    hasMore = false;
    offline = false;
    reads = 0;
    whileReading = null;
    allowed = true;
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

  test('signing out also cancels reminders a background message set', () async {
    scheduled = {'pushed'};
    final p = provider();
    p.clearUserData();
    await pumpEventQueue();
    expect(cancelled, ['pushed']);
  });

  group('repairing reminders after lost messages', () {
    ActionItemWithMetadata open(String id, {DateTime? dueAt}) =>
        ActionItemWithMetadata(id: id, description: id, completed: false, dueAt: dueAt ?? soon);

    // The provider reads its list once by itself; these tests are about what comes after.
    Future<ActionItemsProvider> opened() async {
      final p = provider();
      await p.ensureLoaded();
      synced.clear();
      cancelled.clear();
      reads = 0;
      return p;
    }

    test('sets the reminders whose message never arrived', () async {
      rows = [open('a'), open('b')];
      scheduled = {'a'};
      final p = await opened();
      await p.repairReminders();
      expect(synced.map((i) => i.id), ['b']);
      expect(cancelled, isEmpty);
    });

    test('cancels the reminder of a task finished or deleted elsewhere', () async {
      rows = [open('a')];
      scheduled = {'a', 'gone'};
      final p = await opened();
      await p.repairReminders();
      expect(cancelled, ['gone']);
    });

    test('a finished task in the answer loses its reminder and is never given one', () async {
      final p = await opened();
      rows = [open('a').copyWith(completed: true), open('b').copyWith(completed: true)];
      scheduled = {'a'};
      await p.repairReminders();
      expect(cancelled, ['a']);
      expect(synced, isEmpty);
    });

    test('picks up a due time changed elsewhere', () async {
      rows = [open('a')];
      scheduled = {'a'};
      final p = await opened();
      final later = soon.add(const Duration(hours: 3));
      rows = [open('a', dueAt: later)];
      await p.repairReminders();
      expect(synced.last.dueAt, later);
    });

    test('cancels nothing when the answer is partial, and changes nothing when it failed', () async {
      rows = [open('a')];
      scheduled = {'a', 'unknown'};
      hasMore = true;
      await (await opened()).repairReminders();
      expect(cancelled, isEmpty);

      final p = await opened();
      offline = true;
      await p.repairReminders();
      expect([...synced, ...cancelled], isEmpty);

      offline = false;
      hasMore = false;
      await p.repairReminders();
      expect(cancelled, ['unknown'], reason: 'a failed read does not delay the next try');
    });

    test('leaves a task that was changed here during the read', () async {
      rows = [open('a'), open('b')];
      scheduled = {'a', 'b'};
      final p = await opened();
      whileReading = () async {
        whileReading = null;
        await p.updateActionItemState(rows[0], true);
      };
      scheduled = {'b'};
      await p.repairReminders();
      expect(synced.map((i) => (i.id, i.completed)), [('a', true)], reason: 'the older answer must not rearm it');
    });

    test('changes nothing after signing out during the read', () async {
      final p = await opened();
      rows = [open('a')];
      whileReading = () async => p.clearUserData();
      await p.repairReminders();
      expect(synced, isEmpty);
    });

    test('leaves a reminder on screen for a task that just came due', () async {
      rows = [open('a', dueAt: DateTime.now().subtract(const Duration(minutes: 5)))];
      scheduled = {'a'};
      await (await opened()).repairReminders();
      expect([...synced, ...cancelled], isEmpty);
    });

    test('coming back several times in a minute reads once', () async {
      final p = await opened();
      await p.repairReminders();
      await p.repairReminders();
      expect(reads, 1);
    });
  });

  group('a task cancelled or replaced elsewhere, still marked not completed', () {
    late Set<int> device; // notification ids waiting on the phone
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    const channel = MethodChannel('awesome_notifications');

    setUp(() {
      final waiting = <int, Map<Object?, Object?>>{};
      device = {};
      AwesomeNotificationsPlatform.operatingSystem = 'android';
      AwesomeNotificationsPlatform.resetInstance();
      messenger.setMockMethodCallHandler(channel, (call) async {
        switch (call.method) {
          case 'createNewNotification':
            final id = ((call.arguments as Map)['content'] as Map)['id'] as int;
            waiting[id] = Map.of(call.arguments as Map);
            device.add(id);
          case 'cancelNotification':
            waiting.remove(call.arguments);
            device.remove(call.arguments);
          case 'listAllSchedules':
            return waiting.values.toList();
          case final m when m.endsWith('TimeZoneIdentifier'):
            return 'UTC';
        }
        return true;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    });

    for (final status in ['cancelled', 'superseded']) {
      Future<ActionItemsProvider> withReminder() async {
        rows = [
          ActionItemWithMetadata(id: 'a', description: 'A', completed: false, dueAt: soon),
          ActionItemWithMetadata(id: 'b', description: 'B', completed: false, dueAt: soon),
        ];
        final p = provider(
          reminders: TaskReminders(
            sync: ActionItemNotificationHandler.syncReminder,
            cancel: ActionItemNotificationHandler.cancelNotification,
            scheduled: ActionItemNotificationHandler.scheduledTaskIds,
          ),
        );
        await p.ensureLoaded();
        await pumpEventQueue();
        expect(device, hasLength(2));
        rows = [rows[0].copyWith(status: status), rows[1]];
        return p;
      }

      final onlyB = {ActionItemNotificationHandler.notificationIdFor('b')};

      test('loses its reminder when the list refreshes ($status)', () async {
        final p = await withReminder();
        await p.fetchActionItems();
        await pumpEventQueue();
        expect(device, onlyB);
      });

      test('loses its reminder on return to the app, even from a partial answer ($status)', () async {
        final p = await withReminder();
        hasMore = true;
        await p.repairReminders();
        await pumpEventQueue();
        expect(device, onlyB);
      });
    }
  });
}
