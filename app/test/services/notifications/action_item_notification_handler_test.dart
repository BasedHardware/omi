import 'dart:convert';
import 'dart:io';

import 'package:awesome_notifications/awesome_notifications_platform_interface.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences_platform_interface/in_memory_shared_preferences_async.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_async_platform_interface.dart';

import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/services/notifications/action_item_notification_handler.dart';

void main() {
  group('reminderTimeFor', () {
    final now = DateTime(2026, 12, 14, 9, 0);

    test('a task due in five minutes reminds at its due time, not an hour early or never', () {
      final dueAt = now.add(const Duration(minutes: 5));
      expect(ActionItemNotificationHandler.reminderTimeFor(dueAt, now: now), dueAt);
    });

    test('a task due tomorrow reminds at its due time', () {
      final dueAt = now.add(const Duration(days: 1));
      expect(ActionItemNotificationHandler.reminderTimeFor(dueAt, now: now), dueAt);
    });

    test('a UTC due time from the server reminds at the same instant in local time', () {
      final dueAt = now.add(const Duration(minutes: 5)).toUtc();
      final reminder = ActionItemNotificationHandler.reminderTimeFor(dueAt, now: now)!;
      expect(reminder.isUtc, isFalse);
      expect(reminder.isAtSameMomentAs(dueAt), isTrue);
    });

    test('a due time already passed has no reminder', () {
      expect(ActionItemNotificationHandler.reminderTimeFor(now.subtract(const Duration(minutes: 1)), now: now), isNull);
      expect(ActionItemNotificationHandler.reminderTimeFor(now, now: now), isNull);
    });
  });

  group('notificationIdFor', () {
    test('is a fixed value for a task ID, so a reminder scheduled before a restart can be cancelled after it', () {
      // FNV-1a pinned values: String.hashCode differs between processes and cannot be pinned.
      expect(ActionItemNotificationHandler.notificationIdFor('task-1'), 137425990);
      expect(ActionItemNotificationHandler.notificationIdFor('6a1b2c3d4e5f'), 1967024727);
    });

    test('fits a signed 32-bit notification ID and separates tasks', () {
      final ids = {
        for (var i = 0; i < 1000; i++) ActionItemNotificationHandler.notificationIdFor('task-$i'),
      };
      expect(ids, hasLength(1000));
      expect(ids.every((id) => id >= 0 && id <= 0x7fffffff), isTrue);
    });
  });

  group('silent messages', () {
    TestWidgetsFlutterBinding.ensureInitialized();
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    const channel = MethodChannel('awesome_notifications');
    final due = DateTime.now().add(const Duration(days: 2)).toUtc().toIso8601String();
    late Map<int, Map<Object?, Object?>> device; // reminders waiting on the phone, by notification id

    setUp(() {
      device = {};
      SharedPreferencesAsyncPlatform.instance = InMemorySharedPreferencesAsync.empty();
      AwesomeNotificationsPlatform.operatingSystem = 'android';
      AwesomeNotificationsPlatform.resetInstance();
      messenger.setMockMethodCallHandler(channel, (call) async {
        switch (call.method) {
          case 'createNewNotification':
            final content = (call.arguments as Map)['content'] as Map;
            device[content['id'] as int] = Map.of(call.arguments as Map);
          case 'cancelNotification':
            device.remove(call.arguments);
          case 'listAllSchedules':
            return device.values.toList();
          case final m when m.endsWith('TimeZoneIdentifier'):
            return 'UTC';
        }
        return true;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    });

    Future<Set<String>?> waiting() => ActionItemNotificationHandler.scheduledTaskIds();
    Future<void> receive(Map<String, dynamic> data) => ActionItemNotificationHandler.handleMessage(data, 'channel');
    Map<String, dynamic> reminder(String id, {int? sentAt, String type = 'action_item_reminder', String? items}) => {
          'type': type,
          'action_item_id': id,
          'description': 'Task $id',
          'due_at': due,
          if (sentAt != null) 'sent_at': '$sentAt',
          if (items != null) 'items': items,
        };

    test('one message of a batch sets the reminder of every task created with it', () async {
      final items = jsonEncode([
        for (final id in ['b', 'c', 'd', 'e']) {'id': id, 'description': 'Task $id', 'due_at': due},
      ]);
      await receive(reminder('a', sentAt: 10, items: items));
      expect(await waiting(), {'a', 'b', 'c', 'd', 'e'});
    });

    test('messages without the newer fields, and unreadable ones, still set their own task', () async {
      await receive(reminder('a'));
      await receive(reminder('b', items: 'not json'));
      await receive({'type': 'action_item_reminder'});
      expect(await waiting(), {'a', 'b'});
    });

    test('deleting several tasks at once cancels each reminder', () async {
      await receive(reminder('a'));
      await receive(reminder('b'));
      await receive({'type': 'action_item_batch_delete', 'ids': 'a,b'});
      expect(await waiting(), isEmpty);
    });

    test('a reminder sent before its task was finished does not bring it back when it arrives after', () async {
      await receive({'type': 'action_item_delete', 'action_item_id': 'a', 'sent_at': '20'});
      await receive(reminder('a', sentAt: 10));
      final batch = jsonEncode([
        {'id': 'a', 'description': 'Task a', 'due_at': due},
      ]);
      await receive(reminder('b', sentAt: 11, items: batch));
      expect(await waiting(), {'b'});

      await receive(reminder('a', sentAt: 30, type: 'action_item_update'));
      expect(await waiting(), {'a', 'b'}, reason: 'the task was reopened later');
    });

    test('the same message twice leaves one reminder', () async {
      await receive(reminder('a', sentAt: 10));
      await receive(reminder('a', sentAt: 10));
      expect(device, hasLength(1));
    });

    test('messages arriving together apply in order', () async {
      await Future.wait([
        receive(reminder('a', sentAt: 10)),
        receive({'type': 'action_item_delete', 'action_item_id': 'a', 'sent_at': '20'}),
      ]);
      expect(await waiting(), isEmpty);
    });

    test('a task the server no longer treats as open has no reminder', () async {
      await receive(reminder('a'));
      await ActionItemNotificationHandler.syncReminder(
        ActionItemWithMetadata(
            id: 'a', description: 'A', completed: false, dueAt: DateTime.parse(due), status: 'cancelled'),
      );
      expect(await waiting(), isEmpty);
    });

    test('both entry points use this handler, and the background one is set before the first await', () {
      // Static wiring check: neither entry point can be called from a test.
      final main = File('lib/main.dart').readAsStringSync();
      final foreground = File('lib/services/notifications/notification_service_fcm.dart').readAsStringSync();
      for (final source in [main, foreground]) {
        expect(source, contains('ActionItemNotificationHandler.handles(data)'));
      }
      final start = main.substring(main.indexOf('void main() {'));
      final registered = start.indexOf('FirebaseMessaging.onBackgroundMessage(_firebaseMessagingBackgroundHandler)');
      expect(registered, isNonNegative);
      expect(registered, lessThan(start.indexOf('await ')));
    });
  });
}
