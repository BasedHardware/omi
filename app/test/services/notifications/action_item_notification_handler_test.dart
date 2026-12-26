import 'dart:async';

import 'package:awesome_notifications/awesome_notifications.dart';
import 'package:awesome_notifications/awesome_notifications_platform_interface.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/notifications/action_item_notification_handler.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('cancelPendingReminders', () {
    const channel = MethodChannel('awesome_notifications');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    late List<int> cancelled;

    void phoneHolds(FutureOr<Object?> Function() list) {
      cancelled = [];
      AwesomeNotificationsPlatform.operatingSystem = 'android';
      AwesomeNotificationsPlatform.resetInstance();
      messenger.setMockMethodCallHandler(channel, (call) async {
        if (call.method == 'listAllSchedules') return list();
        if (call.method == 'cancelNotification') cancelled.add(call.arguments as int);
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    }

    Map<String, Object?> pending(int id, Map<String, String> payload) => NotificationModel(
          content: NotificationContent(id: id, channelKey: 'channel', title: 't', body: 'b', payload: payload),
          schedule: NotificationCalendar.fromDate(date: DateTime.now().add(const Duration(hours: 1))),
        ).toMap();

    test('cancels each task reminder the phone holds, known to this run or not, and nothing else', () async {
      phoneHolds(() => [
            pending(11, {'action_item_id': 'before-restart', 'navigate_to': '/action-items'}),
            pending(12, {'navigate_to': '/settings/device'}),
            pending(13, {'action_item_id': 'silent-push', 'navigate_to': '/action-items'}),
          ]);
      await ActionItemNotificationHandler.cancelPendingReminders();
      await pumpEventQueue();
      expect(cancelled, [11, 13]);
    });

    test('a phone that refuses the list does not fail the sign-out', () async {
      phoneHolds(() => throw PlatformException(code: 'INITIALIZATION_EXCEPTION'));
      await ActionItemNotificationHandler.cancelPendingReminders();
      expect(cancelled, isEmpty);
    });

    testWidgets('a list that never comes holds up nobody, and cancels nothing when it comes late', (tester) async {
      final list = Completer<Object?>();
      phoneHolds(() => list.future);
      var done = false;
      unawaited(ActionItemNotificationHandler.cancelPendingReminders().then((_) => done = true));
      await tester.pump(const Duration(seconds: 2));
      expect(done, isTrue);
      list.complete([
        pending(11, {'action_item_id': 'next-account'}),
      ]);
      await tester.pump();
      expect(cancelled, isEmpty);
    });
  });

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
}
