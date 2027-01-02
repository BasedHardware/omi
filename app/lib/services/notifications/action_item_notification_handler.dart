import 'dart:async';

import 'package:awesome_notifications/awesome_notifications.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_service.dart';

/// Shared handler for action item notifications
class ActionItemNotificationHandler {
  static final _awesomeNotifications = AwesomeNotifications();
  static const _channelKey = 'channel';

  /// Stable notification ID for a task. `String.hashCode` is salted per process,
  /// so a reminder scheduled before a restart could not be cancelled after it.
  /// 32-bit FNV-1a, kept to 31 bits because both platforms store a signed 32-bit int.
  static int notificationIdFor(String actionItemId) {
    const offsetBasis = 2166136261;
    const prime = 16777619;
    var hash = offsetBasis;
    for (final unit in actionItemId.codeUnits) {
      hash = ((hash ^ unit) * prime) & 0xffffffff;
    }
    return hash & 0x7fffffff;
  }

  /// The reminder fires at the task's due time; a due time already passed has none.
  static DateTime? reminderTimeFor(DateTime dueAt, {DateTime? now}) {
    final local = dueAt.toLocal();
    return local.isAfter(now ?? DateTime.now()) ? local : null;
  }

  /// Schedules or cancels the on-device reminder so it matches [item]: an open task
  /// with a future due time has one, anything else has none. False when the reminder
  /// could not be scheduled (notifications not allowed, or an error), so a later sync retries.
  static Future<bool> syncReminder(ActionItemWithMetadata item) async {
    final dueAt = item.dueAt;
    if (item.completed || dueAt == null || reminderTimeFor(dueAt) == null) {
      await cancelNotification(item.id);
      return true;
    }
    return scheduleNotification(
      actionItemId: item.id,
      description: item.description,
      dueAtIso: dueAt.toUtc().toIso8601String(),
      channelKey: _channelKey,
    );
  }

  /// Schedule a local notification for an action item reminder at its due time.
  /// Rescheduling the same task replaces its pending reminder (same ID).
  /// True when the reminder was scheduled or its due time has passed.
  static Future<bool> scheduleNotification({
    required String actionItemId,
    required String description,
    required String dueAtIso,
    required String channelKey,
  }) async {
    try {
      final allowed = await _awesomeNotifications.isNotificationAllowed();
      if (!allowed) {
        return false;
      }

      final reminderTime = reminderTimeFor(DateTime.parse(dueAtIso));
      if (reminderTime == null) {
        Logger.debug('[ActionItem] Due time is in the past, skipping: $actionItemId');
        return true;
      }

      final ctx = globalNavigatorKey.currentContext;
      return await _awesomeNotifications.createNotification(
        content: NotificationContent(
          id: notificationIdFor(actionItemId),
          channelKey: channelKey,
          title: '⏰ ${ctx?.l10n.actionItemReminderTitle ?? 'Omi Reminder'}',
          body: description,
          payload: {'action_item_id': actionItemId, 'navigate_to': '/action-items'},
          notificationLayout: NotificationLayout.Default,
          wakeUpScreen: true,
          category: NotificationCategory.Reminder,
        ),
        schedule: NotificationCalendar.fromDate(date: reminderTime),
      );
    } catch (e) {
      Logger.debug('[ActionItem] Error scheduling notification: $e');
      return false;
    }
  }

  /// Cancel a scheduled notification for an action item
  static Future<void> cancelNotification(String actionItemId) async {
    try {
      await _awesomeNotifications.cancel(notificationIdFor(actionItemId));
    } catch (e) {
      Logger.debug('[ActionItem] Error cancelling notification: $e');
    }
  }

  /// Runs [data] if it is an action item message. The background isolate's dispatch.
  static Future<bool> dispatchBackgroundFcmData(Map<String, dynamic> data, String channelKey) async {
    switch (data['type']) {
      case 'action_item_reminder':
        await handleReminderMessage(data, channelKey);
      case 'action_item_update':
        await handleUpdateMessage(data, channelKey);
      case 'action_item_delete':
        await handleDeletionMessage(data);
      case 'action_item_batch_delete':
        await handleBatchDeletionMessage(data);
      default:
        return false;
    }
    return true;
  }

  /// Handle action item reminder data message
  static Future<void> handleReminderMessage(Map<String, dynamic> data, String channelKey) async {
    final actionItemId = data['action_item_id'];
    final description = data['description'];
    final dueAt = data['due_at'];

    if (actionItemId == null || description == null || dueAt == null) {
      Logger.debug('[ActionItem] Invalid reminder data');
      return;
    }

    await scheduleNotification(
      actionItemId: actionItemId,
      description: description,
      dueAtIso: dueAt,
      channelKey: channelKey,
    );
  }

  /// Handle action item update data message
  static Future<void> handleUpdateMessage(Map<String, dynamic> data, String channelKey) async {
    final actionItemId = data['action_item_id'];
    final description = data['description'];
    final dueAt = data['due_at'];

    if (actionItemId == null || description == null || dueAt == null) {
      Logger.debug('[ActionItem] Invalid update data');
      return;
    }

    // Cancel existing notification and reschedule with new data
    await cancelNotification(actionItemId);
    await scheduleNotification(
      actionItemId: actionItemId,
      description: description,
      dueAtIso: dueAt,
      channelKey: channelKey,
    );
  }

  /// Handle action item deletion data message
  static Future<void> handleDeletionMessage(Map<String, dynamic> data) async {
    final actionItemId = data['action_item_id'];

    if (actionItemId == null) {
      Logger.debug('[ActionItem] Invalid deletion data');
      return;
    }

    await cancelNotification(actionItemId);
  }

  /// Handle bulk action item deletion data message. Backend packs ids into a
  /// comma-joined string because FCM data values must be strings; we just
  /// fan out cancellation client-side — no network involved.
  static Future<void> handleBatchDeletionMessage(Map<String, dynamic> data) async {
    final raw = data['ids'];
    if (raw == null || raw.toString().isEmpty) {
      Logger.debug('[ActionItem] Invalid batch deletion data');
      return;
    }
    final ids = raw.toString().split(',').where((id) => id.isNotEmpty);
    for (final id in ids) {
      await cancelNotification(id);
    }
  }
}

/// Keeps the device's task reminders in step with the tasks one provider holds, so a task's
/// reminder does not depend on a background push reaching the phone. Remembers what each
/// reminder was last synced from, so an unchanged refresh reschedules nothing; a reminder that
/// could not be scheduled (for example, notifications were off) is retried on the next sync.
class TaskReminders {
  TaskReminders({
    Future<bool> Function(ActionItemWithMetadata item)? sync,
    Future<void> Function(String id)? cancel,
  })  : _sync = sync ?? (PlatformService.isMobile ? ActionItemNotificationHandler.syncReminder : (_) async => true),
        _cancel =
            cancel ?? (PlatformService.isMobile ? ActionItemNotificationHandler.cancelNotification : (_) async {});

  final Future<bool> Function(ActionItemWithMetadata item) _sync;
  final Future<void> Function(String id) _cancel;
  final Map<String, (bool, DateTime?, String)> _synced = {};

  void sync(Iterable<ActionItemWithMetadata> items) {
    for (final item in items) {
      final state = (item.completed, item.dueAt, item.description);
      if (_synced[item.id] == state) continue;
      _synced[item.id] = state;
      unawaited(_sync(item).then((ok) {
        if (!ok && _synced[item.id] == state) _synced.remove(item.id);
      }));
    }
  }

  void cancel(String id) {
    _synced.remove(id);
    unawaited(_cancel(id));
  }

  void cancelAll() => _synced.keys.toList().forEach(cancel);
}
