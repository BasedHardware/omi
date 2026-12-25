import 'dart:io';

import 'package:clock/clock.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/services/integrations/apple_reminders_service.dart';
import 'package:omi/services/integrations/apple_reminders_sync_service.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// One phone's reminder store: reminder id to title.
class _Phone implements AppleRemindersService {
  _Phone(this.reminders);

  Map<String, String> reminders;
  final otherLists = <String, String>{};
  bool permission = true;
  void Function()? onListRead;

  @override
  bool get isAvailable => true;

  @override
  Future<bool> hasPermission() async => permission;

  @override
  Future<Map<String, Map<String, dynamic>>> getRemindersStatus(Map<String, String> mappings) async {
    if (!permission) return {};
    final all = {...reminders, ...otherLists};
    return mappings.map((task, reminder) => MapEntry(
          task,
          all.containsKey(reminder)
              ? {'exists': true, 'completed': false, 'title': all[reminder]}
              : <String, dynamic>{'exists': false},
        ));
  }

  @override
  Future<List<String>> getExistingReminders({String? listName}) async {
    final titles = permission ? reminders.values.toList() : <String>[];
    onListRead?.call();
    return titles;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Map<String, String> _reminders(Iterable<int> numbers) => {for (final n in numbers) 'reminder-$n': 'Task $n'};

void main() {
  late Directory caches;
  late List<int> tasks;
  late List<String> deleted;
  late bool deleteSucceeds;
  late DateTime now;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'account-a'});
    await SharedPreferencesUtil.init();
    caches = await Directory.systemTemp.createTemp('omi-reminders');
    tasks = List.generate(20, (n) => n);
    deleted = [];
    deleteSucceeds = true;
    now = DateTime.utc(2030);
  });

  tearDown(() => caches.delete(recursive: true));

  // A new service each time: the 30 second cooldown is per instance, as after an app restart.
  // Passes are two days apart unless a test says otherwise, so only the rule under test holds a delete.
  Future<void> resume(_Phone phone, {Directory? directory, Duration after = const Duration(days: 2)}) {
    now = now.add(after);
    final service = AppleRemindersSyncService.forTesting(
      reminders: phone,
      directory: directory ?? caches,
      syncBatch: (_) async => const {},
      deleteTask: (id) async {
        if (!deleteSucceeds) return false;
        deleted.add(id);
        tasks.remove(int.parse(id.split('-').last));
        return true;
      },
      fetch: () async => PendingSyncResponse(pendingExport: const [], syncedItems: [
        for (final n in tasks)
          ActionItemWithMetadata(
            id: 'task-$n',
            description: 'Task $n',
            completed: false,
            exported: true,
            exportPlatform: 'apple_reminders',
            appleReminderId: 'reminder-$n',
          ),
      ]),
    );
    return withClock(Clock.fixed(now), service.syncOnForegroundResume);
  }

  test('a new phone that has none of the reminders deletes nothing', () async {
    final phone = _Phone({'other': 'Buy milk'});
    await resume(phone);
    await resume(phone);
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('a new phone that has only some of the reminders deletes nothing', () async {
    final phone = _Phone(_reminders(Iterable.generate(17)));
    await resume(phone);
    await resume(phone);
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('a reminder the person removed deletes only its task, once it has stayed missing for a day', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders.remove('reminder-7');
    await resume(phone);
    await resume(phone, after: const Duration(hours: 23));
    expect(deleted, isEmpty);
    await resume(phone, after: const Duration(hours: 1));
    expect(deleted, ['task-7']);
    await resume(phone);
    expect(deleted, ['task-7']);
  });

  test('reminders still coming back from iCloud keep their tasks', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders = _reminders(Iterable.generate(16));
    await resume(phone);
    phone.reminders = _reminders(tasks);
    await resume(phone, after: const Duration(hours: 2));
    // Missing again later: the day starts over.
    phone.reminders.remove('reminder-19');
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('a failed delete is tried again on the next pass', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders.remove('reminder-7');
    await resume(phone);
    deleteSucceeds = false;
    await resume(phone);
    expect(deleted, isEmpty);
    deleteSucceeds = true;
    await resume(phone, after: const Duration(minutes: 1));
    expect(deleted, ['task-7']);
  });

  test('all reminders missing deletes nothing, then or after new reminders appear', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders = {'other': 'Buy milk'};
    await resume(phone);
    // The rebuilt store now links a new task. The old ones must stay out of reach.
    tasks.add(20);
    phone.reminders['reminder-20'] = 'Task 20';
    await resume(phone);
    await resume(phone);
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('a list that comes back incomplete after reading empty deletes nothing', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders = {};
    await resume(phone);
    phone.reminders = _reminders(Iterable.generate(17));
    await resume(phone);
    await resume(phone);
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('more than five removed reminders delete their tasks only after three days', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders = _reminders(Iterable.generate(14));
    await resume(phone);
    await resume(phone);
    await resume(phone, after: const Duration(hours: 23));
    expect(deleted, isEmpty);
    await resume(phone, after: const Duration(hours: 1));
    expect(deleted, [for (var n = 14; n < 20; n++) 'task-$n']);
  });

  test('more than five missing reminders that come back within three days keep their tasks', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders = _reminders(Iterable.generate(14));
    await resume(phone);
    await resume(phone);
    phone.reminders = _reminders(tasks);
    await resume(phone);
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('a reminder that came back under another id keeps its task', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders.remove('reminder-7');
    phone.reminders['new-id'] = 'Task 7';
    await resume(phone);
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('a list that went away does not count as removals while another list remains', () async {
    tasks = [1, 2, 3];
    final phone = _Phone(_reminders([1, 2]))..otherLists.addAll(_reminders([3]));
    await resume(phone);
    phone.reminders = _reminders([3]);
    phone.otherLists.clear();
    await resume(phone);
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('withdrawn access deletes nothing', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders.remove('reminder-7');
    await resume(phone);
    phone.permission = false;
    await resume(phone);
    expect(deleted, isEmpty);

    // Withdrawn part-way through a pass, after the list was read.
    phone.permission = true;
    phone.onListRead = () => phone.permission = false;
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('another account on this phone does not inherit what the first one saw', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders.remove('reminder-7');
    await resume(phone);
    SharedPreferencesUtil().uid = 'account-b';
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('an account switch during a pass deletes nothing', () async {
    final phone = _Phone(_reminders(tasks));
    await resume(phone);
    phone.reminders.remove('reminder-7');
    await resume(phone);
    phone.onListRead = () => SharedPreferencesUtil().uid = 'account-b';
    await resume(phone);
    expect(deleted, isEmpty);
  });

  test('a record that cannot be saved deletes nothing', () async {
    final phone = _Phone(_reminders(tasks));
    final missing = Directory('${caches.path}/missing');
    await resume(phone, directory: missing);
    phone.reminders.remove('reminder-7');
    await resume(phone, directory: missing);
    await resume(phone, directory: missing);
    expect(deleted, isEmpty);
  });
}
