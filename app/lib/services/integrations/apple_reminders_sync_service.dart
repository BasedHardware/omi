import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart';
import 'package:path_provider/path_provider.dart';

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

/// A linked reminder this phone found in its default list, and when it first went missing after that.
typedef SeenReminder = ({String id, DateTime? missingSince});

/// A lookup that finds nothing does not prove that the person removed the reminder. A new phone, a
/// second device, iCloud Reminders switched off and a rebuilt store all look the same.
///
/// [seen] maps task to reminder as the previous pass left it. A missing reminder counts as removed
/// only when it is in [seen], nothing in the list has its title, another reminder from [seen] is
/// still there, and it has stayed missing for [settle], which outlasts an iCloud list filling up
/// again. While more than [fewRemovals] are missing the store is the likelier cause, so each must
/// stay missing for [settleMany] instead.
///
/// The returned `seen` replaces the old one. A missing reminder that breaks the rule is not in it,
/// so its task can't be deleted by a later pass either.
@visibleForTesting
({List<String> removed, Map<String, SeenReminder> seen}) removedAppleReminders({
  required List<ActionItemWithMetadata> tasks,
  required Map<String, Map<String, dynamic>> statuses,
  required Set<String> listTitles,
  required Map<String, SeenReminder> seen,
  required DateTime now,
  int fewRemovals = 5,
  Duration settle = const Duration(days: 1),
  Duration settleMany = const Duration(days: 3),
}) {
  final found = <String, SeenReminder>{};
  final missing = <String, SeenReminder>{};
  for (final task in tasks) {
    final reminderId = task.appleReminderId;
    final status = statuses[task.id];
    if (reminderId == null || status == null) continue;
    final before = seen[task.id];
    if (status['exists'] == true) {
      if (listTitles.contains(status['title'])) found[task.id] = (id: reminderId, missingSince: null);
    } else if (before?.id == reminderId && !listTitles.contains(task.description)) {
      missing[task.id] = (id: reminderId, missingSince: before?.missingSince ?? now);
    }
  }
  final storeIsIntact = found.entries.any((entry) => seen[entry.key]?.id == entry.value.id);
  if (!storeIsIntact) return (removed: const [], seen: found);
  final wait = missing.length > fewRemovals ? settleMany : settle;
  return (
    removed: [
      for (final entry in missing.entries)
        if (now.difference(entry.value.missingSince!) >= wait) entry.key,
    ],
    // Removed ones stay until their deletes are confirmed, so a failed delete is tried again.
    seen: {...found, ...missing},
  );
}

/// What this phone's previous pass saw, for one account.
///
/// Kept in the caches folder because backups leave it out: a phone restored from another phone's
/// backup must not believe it has seen these reminders. Losing the file only means no deletes.
class _SeenReminders {
  _SeenReminders(this._directory);

  final Future<Directory> Function() _directory;

  Future<File> _file() async => File('${(await _directory()).path}/apple_reminders_seen.json');

  Future<Map<String, SeenReminder>> load(String ownerUid) async {
    try {
      final saved = jsonDecode(await (await _file()).readAsString()) as Map<String, dynamic>;
      if (saved['owner'] != ownerUid) return {};
      return (saved['seen'] as Map<String, dynamic>).map((task, value) {
        final missingSince = value['missing_since'] as String?;
        return MapEntry(task, (
          id: value['id'] as String,
          missingSince: missingSince == null ? null : DateTime.parse(missingSince),
        ));
      });
    } catch (_) {
      return {};
    }
  }

  Future<bool> save(String ownerUid, Map<String, SeenReminder> seen) async {
    try {
      final record = {
        'owner': ownerUid,
        'seen': seen.map((task, reminder) => MapEntry(task, {
              'id': reminder.id,
              'missing_since': reminder.missingSince?.toUtc().toIso8601String(),
            })),
      };
      await (await _file()).writeAsString(jsonEncode(record), flush: true);
      return true;
    } catch (error) {
      Logger.debug('[AppleRemindersSync] Seen reminders not saved: ${error.runtimeType}');
      return false;
    }
  }
}

/// Orchestrates bidirectional Apple Reminders sync on foreground resume.
class AppleRemindersSyncService {
  static final AppleRemindersSyncService _instance = AppleRemindersSyncService._internal();
  factory AppleRemindersSyncService() => _instance;
  AppleRemindersSyncService._internal()
      : _remindersService = AppleRemindersService(),
        _fetch = getPendingSyncItems,
        _syncBatch = syncBatchUpdate,
        _deleteTask = deleteActionItem,
        _seenReminders = _SeenReminders(getTemporaryDirectory);

  @visibleForTesting
  AppleRemindersSyncService.forTesting({
    required AppleRemindersService reminders,
    required Future<PendingSyncResponse?> Function() fetch,
    required Future<bool> Function(List<Map<String, dynamic>>) syncBatch,
    required Future<bool> Function(String) deleteTask,
    required Directory directory,
  })  : _remindersService = reminders,
        _fetch = fetch,
        _syncBatch = syncBatch,
        _deleteTask = deleteTask,
        _seenReminders = _SeenReminders(() async => directory);

  DateTime? _lastSyncTime;
  bool _isSyncing = false;
  static const _syncCooldown = Duration(seconds: 30);

  final AppleRemindersService _remindersService;
  final Future<PendingSyncResponse?> Function() _fetch;
  final Future<bool> Function(List<Map<String, dynamic>>) _syncBatch;
  final Future<bool> Function(String) _deleteTask;
  final _SeenReminders _seenReminders;

  Future<void> syncOnForegroundResume() async {
    if (!_remindersService.isAvailable) return;
    if (_isSyncing) return;
    if (_lastSyncTime != null && DateTime.now().difference(_lastSyncTime!) < _syncCooldown) return;
    if (!await _remindersService.hasPermission()) return;

    _isSyncing = true;
    try {
      final ownerUid = SharedPreferencesUtil().uid;
      final syncData = await _fetch();
      if (syncData == null) return;

      final exported = await _performOutboundSync(syncData.pendingExport);
      final stats = await _performBidirectionalSync(syncData.syncedItems, ownerUid: ownerUid);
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

  Future<int> _performOutboundSync(List<ActionItemWithMetadata> pendingItems) async {
    if (pendingItems.isEmpty) return 0;

    final batchUpdates = <Map<String, dynamic>>[];

    for (final item in pendingItems) {
      // Finds the reminder an earlier pass made when the server never recorded it.
      final calendarItemId = await _remindersService.exportTaskReminder(item, ownerUid: SharedPreferencesUtil().uid);

      if (calendarItemId != null) {
        batchUpdates.add({
          'id': item.id,
          'exported': true,
          'export_platform': 'apple_reminders',
          'apple_reminder_id': calendarItemId,
        });
      }
    }

    if (batchUpdates.isNotEmpty) {
      await _syncBatch(batchUpdates);
    }
    return batchUpdates.length;
  }

  Future<Map<String, int>> _performBidirectionalSync(
    List<ActionItemWithMetadata> syncedItems, {
    required String ownerUid,
  }) async {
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

    final deleteIds = await _removedReminders(syncedItems, statuses, ownerUid);
    stats['unlinked'] = deleteIds.length;

    final backendUpdates = <Map<String, dynamic>>[];

    for (final item in syncedItems) {
      if (item.appleReminderId == null) continue;
      final status = statuses[item.id];
      if (status == null) continue;

      if (status['exists'] != true) continue;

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
            clearDueDate: needsDueUpdate && item.dueAt == null,
          );
          stats['titleDuePushed'] = stats['titleDuePushed']! + 1;
        }
      }
    }

    await applyAppleReminderTaskMutations(
      updates: backendUpdates,
      deleteIds: deleteIds,
      syncBatch: _syncBatch,
      deleteTask: (id) async => SharedPreferencesUtil().uid == ownerUid && await _deleteTask(id),
      refreshTaskIndex: () async => SiriIntegration.current.queueRefreshAuthoritativeTasks(expectedUid: ownerUid),
      removeFromIndex: (ids) async => SiriIntegration.current.queueDeleteMany('task', ids, expectedUid: ownerUid),
    );
    return stats;
  }

  Future<List<String>> _removedReminders(
    List<ActionItemWithMetadata> tasks,
    Map<String, Map<String, dynamic>> statuses,
    String ownerUid,
  ) async {
    final listTitles = (await _remindersService.getExistingReminders()).toSet();
    if (ownerUid.isEmpty || !await _remindersService.hasPermission()) return const [];
    final result = removedAppleReminders(
      tasks: tasks,
      statuses: statuses,
      listTitles: listTitles,
      seen: await _seenReminders.load(ownerUid),
      now: clock.now(),
    );
    return await _seenReminders.save(ownerUid, result.seen) ? result.removed : const [];
  }

  bool _dueDatesAreDifferent(DateTime? a, DateTime? b) {
    if (a == null && b == null) return false;
    if (a == null || b == null) return true;
    return a.difference(b).abs() > const Duration(seconds: 60);
  }
}
