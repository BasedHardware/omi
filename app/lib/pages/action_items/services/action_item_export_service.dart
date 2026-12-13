import 'dart:convert';

import 'package:crypto/crypto.dart';

import 'package:omi/backend/http/api/action_items.dart';
import 'package:omi/backend/http/api/task_integrations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/integrations/apple_reminders_service.dart';
import 'package:omi/services/integrations/asana_service.dart';
import 'package:omi/services/integrations/clickup_service.dart';
import 'package:omi/services/integrations/google_tasks_service.dart';
import 'package:omi/services/integrations/todoist_service.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/platform/platform_service.dart';

enum ExportResult { success, alreadyExported, createdPendingSync, failed }

/// The provider owns feedback. Only a confirmed remote creation needs a
/// receipt: retries then repair the Omi status without another external POST.
class ActionItemExportService {
  ActionItemExportService({
    AuthSessionSnapshot? Function()? capture,
    bool Function(AuthSessionSnapshot)? isCurrent,
    Future<bool> Function(ActionItemWithMetadata, TaskIntegrationApp, bool Function())? create,
    Future<ActionItemWithMetadata?> Function(String, String, DateTime, bool Function())? mark,
    void Function(String, String, DateTime)? track,
  })  : _capture = capture ?? (() => AuthService.instance.captureSessionSnapshot()),
        _isCurrent = isCurrent ?? ((owner) => AuthService.instance.isSessionSnapshotCurrent(owner)),
        _create = create ?? _createTask,
        _mark = mark ??
            ((id, key, time, current) =>
                updateActionItem(id, exported: true, exportDate: time, exportPlatform: key, canSend: current)),
        _track = track ??
            ((id, name, time) => PlatformManager.instance.analytics
                .actionItemExported(actionItemId: id, appName: name, timestamp: time));

  static final _shared = ActionItemExportService();

  static Future<ExportResult> export(ActionItemWithMetadata item, TaskIntegrationApp platform) =>
      _shared.exportItem(item, platform);

  final AuthSessionSnapshot? Function() _capture;
  final bool Function(AuthSessionSnapshot) _isCurrent;
  final Future<bool> Function(ActionItemWithMetadata, TaskIntegrationApp, bool Function()) _create;
  final Future<ActionItemWithMetadata?> Function(String, String, DateTime, bool Function()) _mark;
  final void Function(String, String, DateTime) _track;
  final _inFlight = <String, Future<ExportResult>>{};
  final _unsaved = <String, int>{};

  Future<ExportResult> exportItem(ActionItemWithMetadata item, TaskIntegrationApp platform) async {
    if (item.exported) return ExportResult.alreadyExported;
    if (platform == TaskIntegrationApp.appleReminders) return _exportAppleReminders(item);
    if (platform == TaskIntegrationApp.trello || platform == TaskIntegrationApp.monday) return ExportResult.failed;

    final owner = _capture();
    if (owner == null || owner.ownerUid.isEmpty || !_isCurrent(owner) || item.id.isEmpty) return ExportResult.failed;
    final identity = jsonEncode([owner.ownerUid, item.id, platform.key]);
    final key = 'pendingTaskExport:${sha256.convert(utf8.encode(identity))}';
    return _inFlight.putIfAbsent(
        key,
        () => _exportCloud(item, platform, owner, key).whenComplete(() {
              _inFlight.remove(key);
            }));
  }

  static Future<bool> _createTask(
      ActionItemWithMetadata item, TaskIntegrationApp platform, bool Function() current) async {
    final connected = switch (platform) {
      TaskIntegrationApp.todoist => TodoistService().isAuthenticated,
      TaskIntegrationApp.asana => AsanaService().isAuthenticated,
      TaskIntegrationApp.googleTasks => GoogleTasksService().isAuthenticated,
      TaskIntegrationApp.clickup => ClickUpService().isAuthenticated,
      _ => false,
    };
    if (!connected) return false;
    final result = await createTaskViaIntegration(
      platform.key,
      title: item.description,
      description: 'From Omi',
      dueDate: item.dueAt,
      canSend: current,
    );
    return result?['success'] == true;
  }

  Future<ExportResult> _exportCloud(
    ActionItemWithMetadata item,
    TaskIntegrationApp platform,
    AuthSessionSnapshot owner,
    String key,
  ) async {
    bool current() => _isCurrent(owner);
    final prefs = SharedPreferencesUtil();
    var timestamp = _unsaved[key] ?? prefs.getInt(key);
    if (timestamp == 0) {
      try {
        if (!await _create(item, platform, current)) return ExportResult.failed;
      } catch (error) {
        Logger.debug('Task export creation failed: ${error.runtimeType}');
        return ExportResult.failed;
      }
      // The receipt contains only the original creation timestamp. If
      // sign-out raced the response, never repopulate cleared preferences.
      timestamp = DateTime.now().millisecondsSinceEpoch;
      _unsaved[key] = timestamp;
    }

    if (!current()) return ExportResult.createdPendingSync;
    if (_unsaved.containsKey(key)) {
      try {
        if (await prefs.saveInt(key, timestamp)) _unsaved.remove(key);
      } catch (error) {
        Logger.debug('Task export receipt retained in memory: ${error.runtimeType}');
      }
    }

    final time = DateTime.fromMillisecondsSinceEpoch(timestamp);
    if (!current()) return ExportResult.createdPendingSync;
    try {
      final saved = await _mark(item.id, platform.key, time, current);
      if (!current() ||
          saved == null ||
          saved.id != item.id ||
          !saved.exported ||
          saved.exportPlatform != platform.key) {
        return ExportResult.createdPendingSync;
      }
    } catch (error) {
      Logger.debug('Task export status pending: ${error.runtimeType}');
      return ExportResult.createdPendingSync;
    }

    // Cleanup or telemetry failures cannot undo a confirmed export.
    _unsaved.remove(key);
    try {
      await prefs.remove(key);
      if (current()) _track(item.id, platform.displayName, time);
    } catch (error) {
      Logger.debug('Task export post-processing failed: ${error.runtimeType}');
    }
    return ExportResult.success;
  }

  static Future<ExportResult> _exportAppleReminders(ActionItemWithMetadata item) async {
    if (!PlatformService.isApple) return ExportResult.failed;
    final auth = AuthService.instance;
    final owner = auth.captureSessionSnapshot();
    if (owner == null) return ExportResult.failed;
    bool current() => auth.isSessionSnapshotCurrent(owner);

    final service = AppleRemindersService();
    try {
      final hasPermission = await service.hasPermission() || (current() && await service.requestPermission());
      if (!hasPermission || !current()) return ExportResult.failed;

      final calendarItemId = await service.exportTaskReminder(item, ownerUid: owner.ownerUid);
      if (calendarItemId == null || !current()) return ExportResult.failed;

      final exportTime = DateTime.now();
      final saved = await updateActionItem(
        item.id,
        exported: true,
        exportDate: exportTime,
        exportPlatform: 'apple_reminders',
        appleReminderId: calendarItemId,
        canSend: current,
      );
      if (saved == null || !current()) return ExportResult.failed;
      PlatformManager.instance.analytics.actionItemExported(
        actionItemId: item.id,
        appName: 'Apple Reminders',
        timestamp: exportTime,
      );
      return ExportResult.success;
    } catch (e) {
      Logger.debug('Apple Reminders bulk export failed for ${item.id}: $e');
      return ExportResult.failed;
    }
  }
}
