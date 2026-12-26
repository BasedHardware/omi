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

/// The values Omi and the reminder last agreed on for each linked task: `reminder_id`, and
/// `description`, `due_at` and `completed` as the server names them.
typedef AgreedValues = Map<String, Map<String, dynamic>>;

typedef _LastPass = ({Map<String, SeenReminder> seen, AgreedValues agreed});

/// Reminders is the source of truth. A field that changed only in Omi since [agreed] goes out in
/// `push`; any other difference comes in as `pull`, including a title with no agreed value.
///
/// With no agreed value, an unticked box or an absent due date in Reminders is no sign that the
/// person cleared it, so a task that is done or dated in Omi stays that way and goes out.
///
/// Fields that already match are written to [agreed]. The caller adds `pull` and `push` once their
/// writes are confirmed; until then the next pass must reach the same answer.
@visibleForTesting
({Map<String, dynamic> pull, Map<String, dynamic> push}) compareWithReminder({
  required ActionItemWithMetadata task,
  required Map<String, dynamic> status,
  required Map<String, dynamic> agreed,
}) {
  final pull = <String, dynamic>{};
  final push = <String, dynamic>{};
  void compare(String field, Object? inOmi, Object? inReminders, bool Function(Object?, Object?) same) {
    if (same(inOmi, inReminders)) {
      agreed[field] = inReminders;
    } else if (agreed.containsKey(field) && same(inReminders, agreed[field])) {
      push[field] = inOmi;
    } else {
      pull[field] = inReminders;
    }
  }

  agreed.putIfAbsent('completed', () => false);
  agreed.putIfAbsent('due_at', () => null);
  bool equal(Object? a, Object? b) => a == b;
  final title = status['title'] as String? ?? '';
  if (title.isNotEmpty) compare('description', task.description, title, equal);
  compare('due_at', _isoUtc(task.dueAt), _isoUtc(DateTime.tryParse(status['dueDate'] as String? ?? '')), _sameDueDate);
  compare('completed', task.completed, status['completed'] == true, equal);

  // The phone can't take a due date off a reminder, so one cleared in Omi stays different.
  if (push['due_at'] == null) push.remove('due_at');
  return (pull: pull, push: push);
}

String? _isoUtc(DateTime? date) => date?.toUtc().toIso8601String();

/// Reminders keeps whole minutes.
bool _sameDueDate(Object? a, Object? b) {
  if (a == null || b == null) return a == b;
  return DateTime.parse(a as String).difference(DateTime.parse(b as String)).abs() <= const Duration(seconds: 60);
}

/// What this phone's previous pass left, for one account.
///
/// Kept in the caches folder because backups leave it out: a phone restored from another phone's
/// backup must not believe it has seen these reminders. Losing the file means no deletes, and that
/// the next pass compares without agreed values.
class _SeenReminders {
  _SeenReminders(this._directory);

  final Future<Directory> Function() _directory;

  Future<File> _file() async => File('${(await _directory()).path}/apple_reminders_seen.json');

  Future<_LastPass> load(String ownerUid) async {
    try {
      final saved = jsonDecode(await (await _file()).readAsString()) as Map<String, dynamic>;
      if (saved['owner'] != ownerUid) return (seen: <String, SeenReminder>{}, agreed: <String, Map<String, dynamic>>{});
      return (
        seen: (saved['seen'] as Map<String, dynamic>).map((task, value) {
          final missingSince = value['missing_since'] as String?;
          return MapEntry(task, (
            id: value['id'] as String,
            missingSince: missingSince == null ? null : DateTime.parse(missingSince),
          ));
        }),
        agreed: (saved['agreed'] as Map<String, dynamic>? ?? {}).cast<String, Map<String, dynamic>>(),
      );
    } catch (_) {
      return (seen: <String, SeenReminder>{}, agreed: <String, Map<String, dynamic>>{});
    }
  }

  Future<bool> save(String ownerUid, _LastPass pass) async {
    try {
      final record = {
        'owner': ownerUid,
        'seen': pass.seen.map((task, reminder) => MapEntry(task, {
              'id': reminder.id,
              'missing_since': _isoUtc(reminder.missingSince),
            })),
        'agreed': pass.agreed,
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
    required Future<Set<String>> Function(List<Map<String, dynamic>>) syncBatch,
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
  final Future<Set<String>> Function(List<Map<String, dynamic>>) _syncBatch;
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

      final exported = await _performOutboundSync(syncData.pendingExport, ownerUid: ownerUid);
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

  Future<int> _performOutboundSync(List<ActionItemWithMetadata> pendingItems, {required String ownerUid}) async {
    if (pendingItems.isEmpty) return 0;

    final batchUpdates = <Map<String, dynamic>>[];
    bool sameAccount() => SharedPreferencesUtil().uid == ownerUid;

    for (final item in pendingItems) {
      if (!sameAccount()) return 0;
      // Finds the reminder an earlier pass made when the server never recorded it.
      final calendarItemId = await _remindersService.exportTaskReminder(item, ownerUid: ownerUid);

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
      if (!sameAccount()) return 0;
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
    if (syncedItems.isEmpty || ownerUid.isEmpty) return stats;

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

    final lastPass = await _seenReminders.load(ownerUid);
    final (:removed, :seen) = await _removedReminders(syncedItems, statuses, ownerUid, lastPass);
    stats['unlinked'] = removed.length;

    final backendUpdates = <Map<String, dynamic>>[];
    final agreed = <String, Map<String, dynamic>>{};
    bool sameAccount() => SharedPreferencesUtil().uid == ownerUid;

    for (final item in syncedItems) {
      final reminderId = item.appleReminderId;
      if (reminderId == null) continue;
      final before = lastPass.agreed[item.id];
      final values =
          agreed[item.id] = before?['reminder_id'] == reminderId ? {...?before} : {'reminder_id': reminderId};
      final status = statuses[item.id];
      if (status == null || status['exists'] != true) continue;

      final (:pull, :push) = compareWithReminder(task: item, status: status, agreed: values);
      if (pull.isNotEmpty) {
        backendUpdates.add({'id': item.id, ...pull});
        if (pull.containsKey('completed')) stats['completionsPulled'] = stats['completionsPulled']! + 1;
        if (pull.keys.any((field) => field != 'completed')) stats['titleDuePulled'] = stats['titleDuePulled']! + 1;
      }
      if (push.isNotEmpty && sameAccount()) {
        final dueAt = push['due_at'] as String?;
        final pushed = await _remindersService.updateReminderById(
          reminderId,
          title: push['description'] as String?,
          completed: push['completed'] as bool?,
          dueDate: dueAt == null ? null : DateTime.parse(dueAt),
        );
        if (pushed) values.addAll(push);
        if (push.containsKey('completed')) stats['completionsPushed'] = stats['completionsPushed']! + 1;
        if (push.keys.any((field) => field != 'completed')) stats['titleDuePushed'] = stats['titleDuePushed']! + 1;
      }
    }

    await applyAppleReminderTaskMutations(
      updates: backendUpdates,
      deleteIds: removed,
      syncBatch: (updates) async {
        if (!sameAccount()) return false;
        final written = await _syncBatch(updates);
        for (final update in updates) {
          if (written.contains(update['id'])) agreed[update['id']]!.addAll({...update}..remove('id'));
        }
        return written.isNotEmpty;
      },
      deleteTask: (id) async => sameAccount() && await _deleteTask(id),
      refreshTaskIndex: () async => SiriIntegration.current.queueRefreshAuthoritativeTasks(expectedUid: ownerUid),
      removeFromIndex: (ids) async => SiriIntegration.current.queueDeleteMany('task', ids, expectedUid: ownerUid),
    );
    if (sameAccount()) await _seenReminders.save(ownerUid, (seen: seen, agreed: agreed));
    return stats;
  }

  Future<({List<String> removed, Map<String, SeenReminder> seen})> _removedReminders(
    List<ActionItemWithMetadata> tasks,
    Map<String, Map<String, dynamic>> statuses,
    String ownerUid,
    _LastPass lastPass,
  ) async {
    final listTitles = (await _remindersService.getExistingReminders()).toSet();
    if (SharedPreferencesUtil().uid != ownerUid || !await _remindersService.hasPermission()) {
      return (removed: const <String>[], seen: lastPass.seen);
    }
    final result = removedAppleReminders(
      tasks: tasks,
      statuses: statuses,
      listTitles: listTitles,
      seen: lastPass.seen,
      now: clock.now(),
    );
    final saved = await _seenReminders.save(ownerUid, (seen: result.seen, agreed: lastPass.agreed));
    return (removed: saved ? result.removed : const <String>[], seen: result.seen);
  }
}
