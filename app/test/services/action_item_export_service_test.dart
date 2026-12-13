import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/pages/action_items/services/action_item_export_service.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/services/auth/auth_token_result.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const task = ActionItemWithMetadata(id: 'task-id', description: 'Private fixture text', completed: false);
  const alice = AuthSessionSnapshot(ownerUid: 'alice', generation: 1);
  const bob = AuthSessionSnapshot(ownerUid: 'bob', generation: 2);
  const todoist = TaskIntegrationApp.todoist;
  late AuthSessionSnapshot? session;
  late List<String> creates;
  late List<DateTime> marks;
  late List<String> events;
  late bool createOk;
  late bool markOk;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    session = alice;
    creates = [];
    marks = [];
    events = [];
    createOk = true;
    markOk = false;
  });

  ActionItemExportService exporter({
    Future<bool> Function(bool Function())? create,
    Future<ActionItemWithMetadata?> Function(bool Function())? mark,
  }) =>
      ActionItemExportService(
        capture: () => session,
        isCurrent: (owner) => session == owner,
        create: (item, app, current) async {
          creates.add('${session!.ownerUid}/${item.id}/${app.key}');
          return create == null ? createOk : await create(current);
        },
        mark: (id, key, time, current) async {
          marks.add(time);
          if (mark != null) return mark(current);
          return markOk ? task.copyWith(id: id, exported: true, exportPlatform: key, exportDate: time) : null;
        },
        track: (id, name, time) => events.add('$id/$name'),
      );

  for (final app in [todoist, TaskIntegrationApp.asana, TaskIntegrationApp.googleTasks, TaskIntegrationApp.clickup]) {
    test('${app.key}: null status keeps a receipt across refresh and restart, retry only marks', () async {
      final first = exporter();
      expect(await first.exportItem(task, app), ExportResult.createdPendingSync);
      expect(await first.exportItem(task.copyWith(description: 'Refreshed'), app), ExportResult.createdPendingSync);
      expect(events, isEmpty);
      final prefs = SharedPreferencesUtil.rawPreferences!;
      final key = prefs.getKeys().singleWhere((k) => k.startsWith('pendingTaskExport:'));
      expect(key, matches(r'^pendingTaskExport:[a-f0-9]{64}$'));
      final persisted = prefs.getInt(key)!;
      expect(persisted, marks.first.millisecondsSinceEpoch);

      // Rebuild both the prefs cache and exporter from persisted metadata only.
      SharedPreferences.setMockInitialValues({key: persisted});
      await SharedPreferencesUtil.init();
      markOk = true;
      expect(await exporter().exportItem(task, app), ExportResult.success);
      expect(creates, ['alice/task-id/${app.key}']);
      expect(marks, [marks.first, marks.first, marks.first]);
      expect(events, ['task-id/${app.displayName}']);
      expect(SharedPreferencesUtil.rawPreferences!.containsKey(key), isFalse);
    });
  }

  test('rejected creation has no receipt, mark or success event and can be retried', () async {
    final service = exporter();
    createOk = false;
    expect(await service.exportItem(task, todoist), ExportResult.failed);
    expect(marks, isEmpty);
    expect(events, isEmpty);
    createOk = markOk = true;
    expect(await service.exportItem(task, todoist), ExportResult.success);
    expect(creates, hasLength(2));
    expect(marks, hasLength(1));
    expect(events, hasLength(1));
  });

  test('concurrent calls share the create and mark, including when marking throws', () async {
    final post = Completer<bool>();
    final service = exporter(create: (_) => post.future, mark: (_) => throw StateError('offline'));
    final calls = [service.exportItem(task, todoist), service.exportItem(task, todoist)];
    post.complete(true);
    expect(await Future.wait(calls), [ExportResult.createdPendingSync, ExportResult.createdPendingSync]);
    expect(marks, hasLength(1));
    expect(events, isEmpty);
    markOk = true;
    expect(await exporter().exportItem(task, todoist), ExportResult.success);
    expect(creates, hasLength(1));
    expect(marks, hasLength(2));
  });

  test('a late create is recoverable only by its owner for the same task and app', () async {
    final post = Completer<bool>();
    late bool Function() canSend;
    final service = exporter(create: (current) {
      canSend = current;
      return post.future;
    });
    final first = service.exportItem(task, todoist);
    session = bob;
    expect(canSend(), isFalse);
    post.complete(true);
    expect(await first, ExportResult.createdPendingSync);
    expect(marks, isEmpty);
    markOk = true;
    expect(
        SharedPreferencesUtil.rawPreferences!.getKeys().where((key) => key.startsWith('pendingTaskExport:')), isEmpty);
    final next = service;
    expect(await next.exportItem(task, todoist), ExportResult.success);
    session = const AuthSessionSnapshot(ownerUid: 'alice', generation: 3);
    expect(await next.exportItem(task, TaskIntegrationApp.asana), ExportResult.success);
    expect(await next.exportItem(task.copyWith(id: 'other'), todoist), ExportResult.success);
    expect(await next.exportItem(task, todoist), ExportResult.success);
    expect(creates, ['alice/task-id/todoist', 'bob/task-id/todoist', 'alice/task-id/asana', 'alice/other/todoist']);
    expect(marks, hasLength(4));
  });

  test('late or mismatched acknowledgments cannot report success or discard the receipt', () async {
    final saved = task.copyWith(exported: true, exportPlatform: todoist.key);
    final service = exporter(mark: (current) async {
      session = bob;
      expect(current(), isFalse);
      return saved;
    });
    expect(await service.exportItem(task, todoist), ExportResult.createdPendingSync);
    session = alice;
    for (final row in [task, saved.copyWith(id: 'other'), saved.copyWith(exportPlatform: 'asana')]) {
      expect(await exporter(mark: (_) async => row).exportItem(task, todoist), ExportResult.createdPendingSync);
    }
    expect(creates, hasLength(1));
    expect(events, isEmpty);
  });

  test('no create for a missing session, unsupported destination or an exported task', () async {
    final service = exporter();
    expect(await service.exportItem(task.copyWith(exported: true), todoist), ExportResult.alreadyExported);
    expect(await service.exportItem(task, TaskIntegrationApp.monday), ExportResult.failed);
    session = null;
    expect(await service.exportItem(task, todoist), ExportResult.failed);
    expect(creates, isEmpty);
    expect(marks, isEmpty);
  });
}
