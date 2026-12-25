import 'dart:async';
import 'dart:convert';

import 'package:awesome_notifications/awesome_notifications.dart';
import 'package:shared_preferences/shared_preferences.dart';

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

  /// A cancelled or replaced task keeps `completed: false`; only its status tells.
  static bool isOpen(ActionItemWithMetadata item) => !item.completed && item.status == 'active';

  /// Schedules or cancels the on-device reminder so it matches [item]: an open task
  /// with a future due time has one, anything else has none. False when the reminder
  /// could not be scheduled (notifications not allowed, or an error), so a later sync retries.
  static Future<bool> syncReminder(ActionItemWithMetadata item) async {
    final dueAt = item.dueAt;
    if (!isOpen(item) || dueAt == null || reminderTimeFor(dueAt) == null) {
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

  static const _messageTypes = {
    'action_item_reminder',
    'action_item_update',
    'action_item_delete',
    'action_item_batch_delete',
  };

  /// Whether [data] is a silent task-reminder message. The foreground listener and the background
  /// handler both route through here, so a type cannot be understood in only one of them.
  static bool handles(Map<String, dynamic> data) => _messageTypes.contains(data['type']);

  static Future<void> _messages = Future.value();

  /// Applies one silent message, after any that arrived before it.
  static Future<void> handleMessage(Map<String, dynamic> data, String channelKey) =>
      _messages = _messages.then((_) => _applyMessage(data, channelKey)).catchError((Object e) {
        Logger.debug('[ActionItem] Error applying ${data['type']}: ${e.runtimeType}');
      });

  static Future<void> _applyMessage(Map<String, dynamic> data, String channelKey) async {
    final changes = _changesIn(data);
    if (changes.isEmpty) {
      Logger.debug('[ActionItem] Invalid ${data['type']} data');
      return;
    }
    final current = await _dropSuperseded(changes.keys, int.tryParse('${data['sent_at']}'));
    for (final id in current) {
      final reminder = changes[id];
      // An update may leave no reminder to schedule, so the old one goes first.
      if (reminder == null || data['type'] == 'action_item_update') await cancelNotification(id);
      if (reminder == null) continue;
      await scheduleNotification(
        actionItemId: id,
        description: reminder.description,
        dueAtIso: reminder.dueAt,
        channelKey: channelKey,
      );
    }
  }

  /// The tasks a message speaks for: the reminder each should have, or null for none.
  static Map<String, ({String description, String dueAt})?> _changesIn(Map<String, dynamic> data) {
    final type = data['type'];
    if (type == 'action_item_batch_delete') {
      return {
        for (final id in '${data['ids'] ?? ''}'.split(','))
          if (id.isNotEmpty) id: null,
      };
    }
    final id = data['action_item_id'];
    if (type == 'action_item_delete') return {if (id is String) id: null};
    final changes = <String, ({String description, String dueAt})?>{};
    void add(Object? id, Object? description, Object? dueAt) {
      if (id is String && description is String && dueAt is String) {
        changes[id] = (description: description, dueAt: dueAt);
      }
    }

    // Tasks created together: each message also carries the others, so one arriving sets them all.
    final others = data['items'];
    if (others is String) {
      try {
        for (final item in jsonDecode(others) as List) {
          if (item is Map) add(item['id'], item['description'], item['due_at']);
        }
      } catch (_) {
        Logger.debug('[ActionItem] Unreadable reminder items');
      }
    }
    add(id, data['description'], data['due_at']);
    return changes;
  }

  static const _sentAtKey = 'task_reminder_message_sent_at';
  static const _sentAtLimit = 300;

  /// Messages can arrive out of order after the phone was offline: a reminder sent before its task
  /// was finished must not come back. Keeps the ids whose last applied message is not newer than
  /// [sentAt], which for copied tasks is when the server read them. Uncached preferences, because the
  /// background handler runs in its own isolate.
  static Future<List<String>> _dropSuperseded(Iterable<String> ids, int? sentAt) async {
    if (sentAt == null) return ids.toList();
    try {
      final prefs = SharedPreferencesAsync();
      final applied = Map<String, int>.from(jsonDecode(await prefs.getString(_sentAtKey) ?? '{}') as Map);
      final current = ids.where((id) => (applied[id] ?? 0) <= sentAt).toList();
      if (current.isEmpty) return current;
      for (final id in current) {
        applied[id] = sentAt;
      }
      final newest = applied.entries.toList()..sort((a, b) => b.value.compareTo(a.value));
      await prefs.setString(_sentAtKey, jsonEncode(Map.fromEntries(newest.take(_sentAtLimit))));
      return current;
    } catch (e) {
      Logger.debug('[ActionItem] Reminder message order unavailable: ${e.runtimeType}');
      return ids.toList();
    }
  }

  /// Task ids with a reminder waiting on this device, whichever process or message set it.
  /// Null when the device could not say.
  static Future<Set<String>?> scheduledTaskIds() async {
    try {
      return {
        for (final notification in await _awesomeNotifications.listScheduledNotifications())
          if (notification.content?.payload?['action_item_id'] case final String id) id,
      };
    } catch (e) {
      Logger.debug('[ActionItem] Error listing reminders: ${e.runtimeType}');
      return null;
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
    Future<Set<String>?> Function()? scheduled,
  })  : _sync = sync ?? (PlatformService.isMobile ? ActionItemNotificationHandler.syncReminder : (_) async => true),
        _cancel =
            cancel ?? (PlatformService.isMobile ? ActionItemNotificationHandler.cancelNotification : (_) async {}),
        _scheduled =
            scheduled ?? (PlatformService.isMobile ? ActionItemNotificationHandler.scheduledTaskIds : () async => null);

  final Future<bool> Function(ActionItemWithMetadata item) _sync;
  final Future<void> Function(String id) _cancel;
  final Future<Set<String>?> Function() _scheduled;
  final Map<String, (bool, String, DateTime?, String)> _synced = {};

  void sync(Iterable<ActionItemWithMetadata> items) {
    for (final item in items) {
      final state = (item.completed, item.status, item.dueAt, item.description);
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

  /// Includes reminders set by a background message for tasks this process never listed.
  void cancelAll() {
    _account++;
    _repairedAt = null;
    _synced.keys.toList().forEach(cancel);
    unawaited(_scheduled().then((ids) => ids?.forEach(_cancel)));
  }

  int _account = 0;
  DateTime? _repairedAt;

  /// Makes the reminders waiting on the device match the server, whatever messages were lost:
  /// arms the ones missing and cancels those whose task is finished, deleted or undated.
  /// [readDue] returns the tasks with a coming due time, and whether that is all of them;
  /// null when they could not be read, which changes nothing.
  Future<void> repair(Future<(List<ActionItemWithMetadata>, bool)?> Function() readDue) async {
    final last = _repairedAt;
    if (last != null && DateTime.now().difference(last).abs() < const Duration(minutes: 1)) return;
    final account = _account;
    _repairedAt = DateTime.now();
    // Listed before the read: a reminder set while reading is newer than the answer.
    final scheduled = await _scheduled();
    if (scheduled == null || account != _account) return;
    final before = Map.of(_synced);
    final read = await readDue();
    if (account != _account) return;
    if (read == null) {
      _repairedAt = null;
      return;
    }
    final (due, complete) = read;
    final open = due.where(ActionItemNotificationHandler.isOpen).toList();
    bool untouched(String id) => _synced[id] == before[id];
    for (final item in open.where((item) => untouched(item.id))) {
      // Nothing to arm; syncing it would only dismiss a reminder already on screen.
      if (item.dueAt == null || ActionItemNotificationHandler.reminderTimeFor(item.dueAt!) == null) continue;
      if (!scheduled.contains(item.id)) _synced.remove(item.id);
      sync([item]);
    }
    // A partial answer still speaks for the closed tasks in it, not for the ones it left out.
    final openIds = {for (final item in open) item.id};
    final closed = complete ? scheduled : scheduled.intersection({for (final item in due) item.id});
    closed.where((id) => !openIds.contains(id) && untouched(id)).forEach(cancel);
  }
}
