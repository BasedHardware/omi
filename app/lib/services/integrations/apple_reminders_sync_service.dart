import 'dart:async';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/backend/http/api/action_items.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/integrations/apple_reminders_service.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/services/siri_integration.dart';

/// Apply a backend batch and emit only the index changes the backend confirmed.
Future<void> applyAppleReminderTaskMutations({
  required List<Map<String, dynamic>> updates,
  required List<String> deleteIds,
  required Future<bool> Function(List<Map<String, dynamic>>) syncBatch,
  required Future<bool> Function(String) deleteTask,
  required Future<void> Function() refreshTaskIndex,
  required Future<void> Function(List<String>) removeFromIndex,
}) async {
  if (updates.isNotEmpty && await syncBatch(updates)) await refreshTaskIndex();
  final confirmedDeletes = <String>[];
  for (final id in deleteIds) {
    if (await deleteTask(id)) confirmedDeletes.add(id);
  }
  if (confirmedDeletes.isNotEmpty) await removeFromIndex(confirmedDeletes);
}

/// The tasks to delete because their reminder was deleted in Apple Reminders.
///
/// iOS gives every reminder of an account a new identifier when it syncs that account from scratch,
/// and hides them all when the account or its Reminders switch is turned off. None of the linked
/// reminders is found then, which says nothing about any one task, so no task is deleted.
List<String> tasksWithDeletedReminder(Map<String, Map<String, dynamic>> statuses) {
  final missing = [
    for (final MapEntry(key: taskId, value: status) in statuses.entries)
      if (status['exists'] != true) taskId,
  ];
  return missing.length == statuses.length ? const [] : missing;
}

/// Exports [items] and tells the backend. Returns how many it recorded: when the backend did not
/// take the receipt the tasks stay pending, and [export] finds the same reminders next time.
Future<int> exportPendingReminders({
  required List<ActionItemWithMetadata> items,
  required Future<String?> Function(ActionItemWithMetadata) export,
  required Future<bool> Function(List<Map<String, dynamic>>) syncBatch,
}) async {
  final receipts = <Map<String, dynamic>>[];
  for (final item in items) {
    final reminderId = await export(item);
    if (reminderId == null) continue;
    receipts.add({
      'id': item.id,
      'exported': true,
      'export_platform': 'apple_reminders',
      'apple_reminder_id': reminderId,
    });
  }
  if (receipts.isEmpty || !await syncBatch(receipts)) return 0;
  return receipts.length;
}

/// Orchestrates bidirectional Apple Reminders sync on foreground resume.
class AppleRemindersSyncService {
  static final AppleRemindersSyncService _instance = AppleRemindersSyncService._internal();
  factory AppleRemindersSyncService() => _instance;
  AppleRemindersSyncService._internal();

  DateTime? _lastSyncTime;
  bool _isSyncing = false;
  static const _syncCooldown = Duration(seconds: 30);

  final _remindersService = AppleRemindersService();

  Future<void> syncOnForegroundResume() async {
    if (!_remindersService.isAvailable) return;
    if (_isSyncing) return;
    if (_lastSyncTime != null && DateTime.now().difference(_lastSyncTime!) < _syncCooldown) return;
    if (!await _remindersService.hasPermission()) return;

    _isSyncing = true;
    try {
      final syncData = await getPendingSyncItems();
      if (syncData == null) return;

      final ownerUid = SharedPreferencesUtil().uid;
      // exportTaskReminder marks the reminder with its task, so a repeat finds it instead of adding a copy.
      final exported = await exportPendingReminders(
        items: syncData.pendingExport,
        export: (item) => _remindersService.exportTaskReminder(item, ownerUid: ownerUid),
        syncBatch: syncBatchUpdate,
      );
      final stats = await _performBidirectionalSync(syncData.syncedItems);
      _lastSyncTime = DateTime.now();

      PlatformManager.instance.analytics.appleRemindersSyncCompleted(
        pendingExported: exported,
        syncedChecked: stats['checked'] ?? 0,
        completionsPulled: stats['completionsPulled'] ?? 0,
        completionsPushed: stats['completionsPushed'] ?? 0,
        titleDuePulled: stats['titleDuePulled'] ?? 0,
        titleDuePushed: stats['titleDuePushed'] ?? 0,
        remindersUnlinked: stats['unlinked'] ?? 0,
      );
    } catch (e) {
      Logger.debug('[AppleRemindersSync] Error: $e');
    } finally {
      _isSyncing = false;
    }
  }

  Future<Map<String, int>> _performBidirectionalSync(List<ActionItemWithMetadata> syncedItems) async {
    final ownerUid = SharedPreferencesUtil().uid;
    final stats = {
      'checked': 0,
      'completionsPulled': 0,
      'completionsPushed': 0,
      'titleDuePulled': 0,
      'titleDuePushed': 0,
      'unlinked': 0,
    };
    if (syncedItems.isEmpty) return stats;

    final mappings = <String, String>{};
    for (final item in syncedItems) {
      if (item.appleReminderId != null) {
        mappings[item.id] = item.appleReminderId!;
      }
    }
    if (mappings.isEmpty) return stats;

    final statuses = await _remindersService.getRemindersStatus(mappings);
    if (statuses.isEmpty) return stats;
    stats['checked'] = statuses.length;

    final backendUpdates = <Map<String, dynamic>>[];
    final deleteIds = tasksWithDeletedReminder(statuses);
    stats['unlinked'] = deleteIds.length;

    for (final item in syncedItems) {
      if (item.appleReminderId == null) continue;
      final status = statuses[item.id];
      if (status == null) continue;

      final exists = status['exists'] as bool? ?? false;

      if (!exists) continue;

      final reminderCompleted = status['completed'] as bool? ?? false;
      final reminderTitle = status['title'] as String? ?? '';
      final reminderDueDateStr = status['dueDate'] as String?;
      final reminderLastModifiedStr = status['lastModifiedDate'] as String?;

      DateTime? reminderDueDate;
      if (reminderDueDateStr != null) {
        reminderDueDate = DateTime.tryParse(reminderDueDateStr);
      }
      DateTime? reminderLastModified;
      if (reminderLastModifiedStr != null) {
        reminderLastModified = DateTime.tryParse(reminderLastModifiedStr);
      }

      // Completion sync
      if (reminderCompleted && !item.completed) {
        backendUpdates.add({'id': item.id, 'completed': true});
        stats['completionsPulled'] = stats['completionsPulled']! + 1;
      } else if (item.completed && !reminderCompleted) {
        await _remindersService.updateReminderById(item.appleReminderId!, completed: true);
        stats['completionsPushed'] = stats['completionsPushed']! + 1;
      }

      // Title/due date sync (last-writer-wins)
      final appleIsNewer =
          reminderLastModified != null && item.updatedAt != null && reminderLastModified.isAfter(item.updatedAt!);

      if (appleIsNewer) {
        final updates = <String, dynamic>{'id': item.id};
        if (reminderTitle.isNotEmpty && reminderTitle != item.description) {
          updates['description'] = reminderTitle;
        }
        if (_dueDatesAreDifferent(item.dueAt, reminderDueDate)) {
          updates['due_at'] = reminderDueDate?.toUtc().toIso8601String();
        }
        if (updates.length > 1) {
          backendUpdates.add(updates);
          stats['titleDuePulled'] = stats['titleDuePulled']! + 1;
        }
      } else if (item.updatedAt != null &&
          (reminderLastModified == null || item.updatedAt!.isAfter(reminderLastModified))) {
        final needsTitleUpdate = reminderTitle != item.description;
        final needsDueUpdate = _dueDatesAreDifferent(item.dueAt, reminderDueDate);

        if (needsTitleUpdate || needsDueUpdate) {
          await _remindersService.updateReminderById(
            item.appleReminderId!,
            title: needsTitleUpdate ? item.description : null,
            dueDate: needsDueUpdate ? item.dueAt : null,
          );
          stats['titleDuePushed'] = stats['titleDuePushed']! + 1;
        }
      }
    }

    await applyAppleReminderTaskMutations(
      updates: backendUpdates,
      deleteIds: deleteIds,
      syncBatch: syncBatchUpdate,
      deleteTask: deleteActionItem,
      refreshTaskIndex: () async => SiriIntegration.current.queueRefreshAuthoritativeTasks(expectedUid: ownerUid),
      removeFromIndex: (ids) async => SiriIntegration.current.queueDeleteMany('task', ids, expectedUid: ownerUid),
    );
    return stats;
  }

  bool _dueDatesAreDifferent(DateTime? a, DateTime? b) {
    if (a == null && b == null) return false;
    if (a == null || b == null) return true;
    return a.difference(b).abs() > const Duration(seconds: 60);
  }
}
