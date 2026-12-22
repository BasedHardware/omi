import 'package:flutter_test/flutter_test.dart';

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
}
