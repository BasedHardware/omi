// Which side wins when a linked task and its Apple reminder differ. Reminders is the source of truth;
// an edit made only in Omi goes out. Deletes are covered by apple_reminders_removed_test.dart.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/action_items.dart' show syncBatchWrittenIds;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/services/integrations/apple_reminders_service.dart';
import 'package:omi/services/integrations/apple_reminders_sync_service.dart';
import 'package:shared_preferences/shared_preferences.dart';

typedef _Values = ({String title, DateTime? due, bool done});

/// The phone's one linked reminder. Like the native side, a write leaves out what it doesn't change.
class _Phone implements AppleRemindersService {
  _Phone(this.reminder);

  _Values reminder;
  bool found = true;
  bool inDefaultList = true;
  bool acceptsWrites = true;
  int writes = 0;
  final exports = <(String, String)>[];
  void Function()? onExport;

  @override
  bool get isAvailable => true;

  @override
  Future<bool> hasPermission() async => true;

  @override
  Future<Map<String, Map<String, dynamic>>> getRemindersStatus(Map<String, String> mappings) async => {
        for (final task in mappings.keys)
          task: {
            'exists': found,
            if (found) ...{
              'title': reminder.title,
              'completed': reminder.done,
              // Swift's formatter: whole seconds, and no key without a date.
              if (reminder.due case final due?) 'dueDate': '${due.toIso8601String().split('.').first}Z',
            },
          },
      };

  @override
  Future<List<String>> getExistingReminders({String? listName}) async => [if (found && inDefaultList) reminder.title];

  @override
  Future<bool> updateReminderById(String id,
      {String? title, bool? completed, DateTime? dueDate, bool clearDueDate = false}) async {
    writes++;
    if (!acceptsWrites) return false;
    reminder = (
      title: title ?? reminder.title,
      due: clearDueDate ? null : dueDate ?? reminder.due,
      done: completed ?? reminder.done,
    );
    return true;
  }

  @override
  Future<String?> exportTaskReminder(ActionItemWithMetadata item, {required String ownerUid}) async {
    exports.add((item.id, ownerUid));
    onExport?.call();
    return 'reminder-of-${item.id}';
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  final monday = DateTime.utc(2030, 1, 7, 9);
  final tuesday = DateTime.utc(2030, 1, 8, 9);
  final friday = DateTime.utc(2030, 1, 11, 9);
  final start = (title: 'Call Sam', due: monday, done: false) as _Values;

  late Directory caches;
  late _Values task;
  late _Phone phone;
  late bool serverAccepts;
  late List<Map<String, dynamic>> uploads;
  late List<ActionItemWithMetadata> pendingExport;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'account-a'});
    await SharedPreferencesUtil.init();
    caches = await Directory.systemTemp.createTemp('omi-reminders');
    task = start;
    phone = _Phone(start);
    serverAccepts = true;
    uploads = [];
    pendingExport = [];
  });

  tearDown(() => caches.delete(recursive: true));

  // A new service each time: the 30 second cooldown is per instance, as after an app restart.
  Future<void> resume({void Function()? afterFetch}) => AppleRemindersSyncService.forTesting(
        reminders: phone,
        directory: caches,
        deleteTask: (_) async => fail('nothing was removed'),
        syncBatch: (updates) async {
          uploads.addAll(updates);
          if (!serverAccepts) return const {};
          for (final update in updates) {
            task = (
              title: update['description'] as String? ?? task.title,
              due: update.containsKey('due_at')
                  ? (update['due_at'] == null ? null : DateTime.parse(update['due_at'] as String))
                  : task.due,
              done: update['completed'] as bool? ?? task.done,
            );
          }
          return {'task'};
        },
        fetch: () async {
          final response = PendingSyncResponse(pendingExport: pendingExport, syncedItems: [
            ActionItemWithMetadata(
              id: 'task',
              description: task.title,
              dueAt: task.due,
              completed: task.done,
              exported: true,
              exportPlatform: 'apple_reminders',
              appleReminderId: 'reminder',
            ),
          ]);
          afterFetch?.call();
          return response;
        },
      ).syncOnForegroundResume();

  void expectBoth(_Values expected) {
    expect(task, expected, reason: 'the Omi task');
    expect(phone.reminder, expected, reason: 'the reminder');
  }

  group('new tasks go out as reminders', () {
    setUp(() => pendingExport = [
          for (final id in ['new-1', 'new-2']) ActionItemWithMetadata(id: id, description: id, completed: false),
        ]);
    void nextAccount() => SharedPreferencesUtil().uid = 'account-b';
    Iterable<dynamic> recorded() => [for (final update in uploads) update['id']];

    test('all of them, for the account that has them', () async {
      await resume();
      expect(phone.exports, [('new-1', 'account-a'), ('new-2', 'account-a')]);
      expect(recorded(), ['new-1', 'new-2']);
    });

    test('none once another account is here', () async {
      await resume(afterFetch: nextAccount);
      expect(phone.exports, isEmpty);
      expect(uploads, isEmpty);
    });

    for (final (which, last) in [('first', 'new-1'), ('last', 'new-2')]) {
      test('and stop when the account changes during the $which one', () async {
        phone.onExport = () {
          if (phone.exports.last.$1 == last) nextAccount();
        };
        await resume();
        expect(phone.exports.last, (last, 'account-a'));
        expect(uploads, isEmpty, reason: 'the next account is not told');
      });
    }
  });

  group('after both sides matched once', () {
    setUp(() => resume());

    final renamed = (title: 'Call Alex', due: monday, done: false) as _Values;
    final moved = (title: 'Call Sam', due: tuesday, done: false) as _Values;
    const _Values undated = (title: 'Call Sam', due: null, done: false);
    final done = (title: 'Call Sam', due: monday, done: true) as _Values;

    for (final (name, change) in [('title', renamed), ('due date', moved), ('tick', done)]) {
      test('a $name changed only in Reminders comes in', () async {
        phone.reminder = change;
        await resume();
        expectBoth(change);
        expect(phone.writes, 0);
      });

      test('a $name changed only in Omi goes out', () async {
        task = change;
        await resume();
        expectBoth(change);
        expect(uploads, isEmpty);
      });
    }

    test('a due date removed in Reminders comes in', () async {
      phone.reminder = undated;
      await resume();
      expectBoth(undated);
    });

    test('a field changed on both sides takes the Reminders value', () async {
      task = (title: 'Omi title', due: tuesday, done: false);
      phone.reminder = (title: 'Reminders title', due: friday, done: false);
      await resume();
      expectBoth((title: 'Reminders title', due: friday, done: false));
      expect(phone.writes, 0);
    });

    test('different fields changed on each side both survive', () async {
      task = renamed;
      phone.reminder = moved;
      await resume();
      expectBoth((title: 'Call Alex', due: tuesday, done: false));
    });

    test('a reminder un-ticked after the task was done reopens the task', () async {
      task = done;
      await resume();
      expectBoth(done);
      phone.reminder = start;
      await resume();
      expectBoth(start);
    });

    test('a task reopened in Omi un-ticks its reminder', () async {
      phone.reminder = done;
      await resume();
      task = start;
      await resume();
      expectBoth(start);
    });

    test('a failed upload is not recorded, so Reminders still wins next time', () async {
      phone.reminder = renamed;
      serverAccepts = false;
      await resume();
      expect(uploads, hasLength(1));
      expect(task, start);

      // Recording the refused title would make this look like an edit made only in Omi.
      task = (title: 'Omi title', due: monday, done: false);
      serverAccepts = true;
      await resume();
      expectBoth(renamed);
    });

    test('a confirmed upload is recorded, so a later Omi edit goes out', () async {
      phone.reminder = renamed;
      await resume();
      task = (title: 'Omi title', due: monday, done: false);
      await resume();
      expectBoth((title: 'Omi title', due: monday, done: false));
    });

    test('a reminder write that fails is tried again, not undone in Omi', () async {
      task = done;
      phone.acceptsWrites = false;
      await resume();
      phone.acceptsWrites = true;
      await resume();
      expectBoth(done);
      expect(uploads, isEmpty);
    });

    test('an account switch during a pass writes to neither side', () async {
      task = done;
      phone.reminder = moved;
      final record = File('${caches.path}/apple_reminders_seen.json');
      final before = await record.readAsString();
      phone.inDefaultList = false;
      await resume(afterFetch: () => SharedPreferencesUtil().uid = 'account-b');
      expect(await record.readAsString(), before);
      expect(uploads, isEmpty);
      expect(phone.writes, 0);
    });

    test('a due date cleared in Omi stays cleared and does not hold up other edits', () async {
      task = undated;
      await resume();
      expect(phone.writes, 0);
      task = (title: 'Call Alex', due: null, done: false);
      await resume();
      expect(task.due, isNull);
      expect(phone.reminder, renamed);
      expect(uploads, isEmpty);
    });

    test('a reminder outside the default list still takes Omi edits', () async {
      phone.inDefaultList = false;
      await resume();
      task = renamed;
      await resume();
      expectBoth(renamed);
    });

    test('a reminder that was missing for a while still takes Omi edits', () async {
      phone.found = false;
      task = renamed;
      await resume();
      phone.found = true;
      await resume();
      expectBoth(renamed);
    });
  });

  test('only the tasks the server wrote are recorded', () async {
    Future<Map<String, dynamic>> sync(String receipt) async {
      await AppleRemindersSyncService.forTesting(
        reminders: phone,
        directory: caches,
        deleteTask: (_) async => fail('nothing was removed'),
        syncBatch: (updates) async => syncBatchWrittenIds(updates, receipt),
        fetch: () async => PendingSyncResponse(pendingExport: const [], syncedItems: [
          for (final id in ['written', 'locked', 'missing'])
            ActionItemWithMetadata(id: id, description: 'Call Sam', completed: false, appleReminderId: 'reminder'),
        ]),
      ).syncOnForegroundResume();
      final saved = jsonDecode(await File('${caches.path}/apple_reminders_seen.json').readAsString());
      return (saved['agreed'] as Map<String, dynamic>).map((id, values) => MapEntry(id, values['description']));
    }

    await sync('{"status":"ok","updated_count":3}');
    phone.reminder = (title: 'Call Alex', due: monday, done: false);
    expect(
      await sync('{"status":"ok","updated_count":1,"updated_ids":["written"],'
          '"locked_ids":["locked"],"missing_ids":["missing"]}'),
      {'written': 'Call Alex', 'locked': 'Call Sam', 'missing': 'Call Sam'},
    );
  });

  group('the first pass after the update', () {
    setUp(() async {
      // What the earlier version left: found reminders, no values.
      await File('${caches.path}/apple_reminders_seen.json').writeAsString(jsonEncode({
        'owner': 'account-a',
        'seen': {
          'task': {'id': 'reminder', 'missing_since': null},
        },
      }));
    });

    test('takes a different title and due date from Reminders', () async {
      phone.reminder = (title: 'Reminders title', due: friday, done: false);
      await resume();
      expectBoth((title: 'Reminders title', due: friday, done: false));
    });

    test('keeps a task done in Omi and ticks its reminder; un-ticking it later reopens the task', () async {
      task = (title: 'Call Sam', due: monday, done: true);
      await resume();
      expectBoth((title: 'Call Sam', due: monday, done: true));
      phone.reminder = start;
      await resume();
      expectBoth(start);
    });

    test('keeps a task done in Omi even when the reminder cannot be written', () async {
      task = (title: 'Call Sam', due: monday, done: true);
      phone.acceptsWrites = false;
      await resume();
      await resume();
      expect(task.done, isTrue);
      expect(uploads, isEmpty);
    });

    test('takes a tick from Reminders', () async {
      phone.reminder = (title: 'Call Sam', due: monday, done: true);
      await resume();
      expectBoth((title: 'Call Sam', due: monday, done: true));
    });

    test('keeps a due date the reminder never had', () async {
      phone.reminder = (title: 'Call Sam', due: null, done: false);
      await resume();
      expectBoth(start);
    });
  });
}
