import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/http/api/task_integrations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/action_items/services/action_item_export_service.dart';
import 'package:omi/pages/action_items/widgets/task_selection_action_bar.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/ui/ui.dart';

TaskIntegrationsResponse status(String? app, {bool todoist = true}) =>
    TaskIntegrationsResponse(defaultApp: app, integrations: {
      'apple_reminders': {'connected': true},
      'todoist': {'connected': todoist}
    });

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });
  TaskIntegrationProvider integrations(Future<TaskIntegrationsResponse?> Function() fetch) =>
      TaskIntegrationProvider(supportsAppleReminders: true, readApplePermission: () async => true, fetchStatus: fetch);

  for (final invalid in [null, '', 'unknown', 'trello']) {
    test('unconfirmed or disconnected default $invalid cannot fall back to Apple', () async {
      final provider = integrations(() async => status(invalid));
      addTearDown(provider.dispose);
      expect(await provider.resolveExportTarget(), isNull);
    });
  }
  test('failed status and disconnected Todoist cannot fall back to permitted Apple', () async {
    var response = status('todoist', todoist: false);
    final provider = integrations(() async => response);
    addTearDown(provider.dispose);
    expect(await provider.resolveExportTarget(), isNull);
    response = status('todoist');
    expect(await provider.resolveExportTarget(), TaskIntegrationApp.todoist);
    final offline = integrations(() async => null);
    addTearDown(offline.dispose);
    expect(await offline.resolveExportTarget(), isNull);
  });
  test('selection or account changes while resolving invalidate the export', () async {
    final read = Completer<TaskIntegrationsResponse?>();
    final provider = TaskIntegrationProvider(
        supportsAppleReminders: true,
        readApplePermission: () async => true,
        fetchStatus: () => read.future,
        setDefaultTaskIntegrationFn: (_) async => true);
    addTearDown(provider.dispose);
    final resolving = provider.resolveExportTarget();
    await Future<void>.value();
    await provider.setSelectedApp(TaskIntegrationApp.appleReminders);
    read.complete(status('todoist'));
    expect(await resolving, isNull);
    final next = Completer<TaskIntegrationsResponse?>();
    final other = integrations(() => next.future);
    addTearDown(other.dispose);
    final stale = other.resolveExportTarget();
    await Future<void>.value();
    other.clearUserData();
    next.complete(status('todoist'));
    expect(await stale, isNull);
  });
  test('bulk resolution waits for a pending saved choice before reading', () async {
    final write = Completer<bool>();
    var saved = 'apple_reminders';
    final provider = TaskIntegrationProvider(
        supportsAppleReminders: true,
        readApplePermission: () async => true,
        fetchStatus: () async => status(saved),
        setDefaultTaskIntegrationFn: (key) async {
          await write.future;
          saved = key;
          return true;
        });
    addTearDown(provider.dispose);
    final saving = provider.setSelectedApp(TaskIntegrationApp.todoist);
    final resolving = provider.resolveExportTarget();
    write.complete(true);
    expect(await saving, isTrue);
    expect(await resolving, TaskIntegrationApp.todoist);
  });

  testWidgets('Todoist resolution does not wait for unrelated Apple permission', (tester) async {
    final permission = Completer<bool>();
    final provider = TaskIntegrationProvider(
        supportsAppleReminders: true,
        readApplePermission: () => permission.future,
        fetchStatus: () async => status('todoist'),
        statusTimeout: const Duration(seconds: 1));
    addTearDown(provider.dispose);
    final result = provider.resolveExportTarget();
    await tester.pump();
    var completed = false;
    unawaited(result.then((_) => completed = true));
    await tester.pump();
    expect(completed, isTrue);
    expect(await result, TaskIntegrationApp.todoist);
    permission.complete(true);
    await tester.pump();
  });

  test('Todoist export remains available when Apple permission API throws', () async {
    final provider = TaskIntegrationProvider(
        supportsAppleReminders: true,
        readApplePermission: () async => throw StateError('EventKit unavailable'),
        fetchStatus: () async => status('todoist'));
    addTearDown(provider.dispose);
    expect(await provider.resolveExportTarget(), TaskIntegrationApp.todoist);
  });

  testWidgets('Apple export still requires its own bounded permission check', (tester) async {
    final permission = Completer<bool>();
    final provider = TaskIntegrationProvider(
        supportsAppleReminders: true,
        readApplePermission: () => permission.future,
        fetchStatus: () async => status('apple_reminders'),
        statusTimeout: const Duration(seconds: 1));
    addTearDown(provider.dispose);
    final result = provider.resolveExportTarget();
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    expect(await result, isNull);
    permission.complete(false);
    await tester.pump();
    expect(await provider.resolveExportTarget(), isNull);
  });
  test('a superseding status load cannot authorize export from the cached selection', () async {
    final pending = <Completer<TaskIntegrationsResponse?>>[];
    final provider = integrations(() {
      final read = Completer<TaskIntegrationsResponse?>();
      pending.add(read);
      return read.future;
    });
    addTearDown(provider.dispose);
    final resolving = provider.resolveExportTarget();
    await Future<void>.value();
    final latest = provider.loadFromBackend(forceRefresh: true);
    pending.first.complete(status('todoist'));
    expect(await resolving, isNull);
    pending.last.complete(status('apple_reminders'));
    await latest;
  });

  Future<ActionItemsProvider> pumpBar(
    WidgetTester tester,
    TaskIntegrationProvider connections,
    List<TaskIntegrationApp> writes, {
    Future<ExportResult> Function(ActionItemWithMetadata, TaskIntegrationApp)? export,
    List<ActionItemWithMetadata> extra = const [],
    Future<void>? writeGate,
  }) async {
    const row = ActionItemWithMetadata(id: 'task', description: 'Synthetic task', completed: false);
    final tasks = ActionItemsProvider(
        getActionItems: (
                {int limit = 50,
                int offset = 0,
                bool? completed,
                String? conversationId,
                DateTime? startDate,
                DateTime? endDate,
                DateTime? dueStartDate,
                DateTime? dueEndDate}) async =>
            ActionItemsResponse(actionItems: [row, ...extra]),
        exportActionItem: (item, app) async {
          writes.add(app);
          if (writeGate != null) await writeGate;
          return export == null ? ExportResult.success : await export(item, app);
        });
    addTearDown(tasks.dispose);
    addTearDown(connections.dispose);
    await tasks.ensureLoaded();
    tasks.startSelectionWithItem(row.id);
    await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks),
          ChangeNotifierProvider<TaskIntegrationProvider>.value(value: connections),
        ],
        child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            theme: buildOmiTheme(brightness: Brightness.dark),
            home: const Scaffold(body: Align(alignment: Alignment.bottomCenter, child: TaskSelectionActionBar())))));
    await tester.pumpAndSettle();
    return tasks;
  }

  testWidgets('real Export uses saved Todoist when Apple is also connected', (tester) async {
    final writes = <TaskIntegrationApp>[];
    final provider = integrations(() async => status('todoist'));
    await provider.loadFromBackend();
    expect(provider.isAppConnected(TaskIntegrationApp.appleReminders), isTrue);
    expect(provider.isAppConnected(TaskIntegrationApp.todoist), isTrue);
    final tasks = await pumpBar(tester, provider, writes);
    await tester.tap(find.text('Export · 1'));
    await tester.pumpAndSettle();
    expect(writes, [TaskIntegrationApp.todoist]);
    expect(tasks.isSelectionMode, isFalse);
    expect(find.textContaining('Todoist'), findsOneWidget);
  });
  for (final width in [340.0, 350.0, 445.0]) {
    testWidgets('the bar fits a pane $width wide with every action in reach', (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = Size(width, 626);
      addTearDown(tester.view.reset);
      final provider = integrations(() async => status('todoist'));
      final tasks = await pumpBar(tester, provider, []);
      expect(tester.takeException(), isNull, reason: 'no overflow');
      final cancel = tester.getRect(find.text('Cancel'));
      final export = tester.getRect(find.text('Export · 1'));
      expect(cancel.left, greaterThanOrEqualTo(0));
      expect(cancel.right, lessThan(tester.getRect(find.byIcon(Icons.drive_file_move_outline)).left));
      expect(export.right, lessThanOrEqualTo(width));
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(tasks.isSelectionMode, isFalse);
    });
  }
  testWidgets('repeated taps during status resolution produce one export', (tester) async {
    final pending = Completer<TaskIntegrationsResponse?>();
    var reads = 0;
    final writes = <TaskIntegrationApp>[];
    await pumpBar(tester, integrations(() {
      reads++;
      return pending.future;
    }), writes);
    await tester.tap(find.text('Export · 1'));
    await tester.pump();
    await tester.tap(find.text('Export'));
    await tester.pump();
    expect(reads, 1);
    pending.complete(status('todoist'));
    await tester.pumpAndSettle();
    expect(writes, [TaskIntegrationApp.todoist]);
  });
  testWidgets('cancel during destination read prevents export', (tester) async {
    final pending = Completer<TaskIntegrationsResponse?>();
    final writes = <TaskIntegrationApp>[];
    final tasks = await pumpBar(tester, integrations(() => pending.future), writes);
    await tester.tap(find.text('Export · 1'));
    await tester.pump();
    await tester.tap(find.text('Cancel'));
    pending.complete(status('todoist'));
    await tester.pumpAndSettle();
    expect(writes, isEmpty);
    expect(tasks.isSelectionMode, isFalse);
  });

  testWidgets('cancelling and selecting the same task again cannot revive a pending export', (tester) async {
    final pending = Completer<TaskIntegrationsResponse?>();
    final writes = <TaskIntegrationApp>[];
    final tasks = await pumpBar(tester, integrations(() => pending.future), writes);
    await tester.tap(find.text('Export · 1'));
    await tester.pump();
    await tester.tap(find.text('Cancel'));
    tasks.startSelection();
    tasks.toggleItemSelection('task');
    await tester.pump();
    pending.complete(status('todoist'));
    await tester.pumpAndSettle();
    expect(writes, isEmpty);
    expect(tasks.selectedItems, {'task'});
    expect(find.text('Export · 1'), findsOneWidget);
  });

  testWidgets('Cancel stays disabled once an export has started writing', (tester) async {
    final gate = Completer<void>();
    final writes = <TaskIntegrationApp>[];
    final tasks = await pumpBar(tester, integrations(() async => status('todoist')), writes, writeGate: gate.future);
    await tester.tap(find.text('Export · 1'));
    await tester.pump();
    expect(writes, [TaskIntegrationApp.todoist]);
    final cancel = find.ancestor(of: find.text('Cancel'), matching: find.byType(OmiButton));
    expect(tester.widget<OmiButton>(cancel).onPressed, isNull);
    expect(tasks.isSelectionMode, isTrue);
    gate.complete();
    await tester.pumpAndSettle();
    expect(tasks.isSelectionMode, isFalse);
  });

  testWidgets('failed destination lookup offers retry rather than reconnecting a verified app', (tester) async {
    var offline = true;
    final writes = <TaskIntegrationApp>[];
    final provider = integrations(() async => offline ? null : status('todoist'));
    await pumpBar(tester, provider, writes);
    await tester.tap(find.text('Export · 1'));
    await tester.pumpAndSettle();
    expect(writes, isEmpty);
    expect(find.text('Try Again'), findsOneWidget);
    expect(find.text('Connect'), findsNothing);
    offline = false;
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(writes, [TaskIntegrationApp.todoist]);
  });

  testWidgets('partial sync keeps the retry selected through refresh without recreating a task', (tester) async {
    const owner = AuthSessionSnapshot(ownerUid: 'alice', generation: 1);
    final creates = <String>[];
    final marks = <String>[];
    final service = ActionItemExportService(
      capture: () => owner,
      isCurrent: (_) => true,
      create: (item, app, current) async {
        creates.add(item.id);
        return item.id != 'rejected' || creates.where((id) => id == 'rejected').length > 1;
      },
      mark: (id, key, time, current) async {
        marks.add(id);
        if (id == 'task' && marks.where((value) => value == id).length == 1) return null;
        return ActionItemWithMetadata(
            id: id, description: 'Saved', completed: false, exported: true, exportPlatform: key);
      },
      track: (_, __, ___) {},
    );
    final tasks = await pumpBar(tester, integrations(() async => status('todoist')), [],
        export: service.exportItem,
        extra: const [
          ActionItemWithMetadata(id: 'saved', description: 'Saved', completed: false),
          ActionItemWithMetadata(id: 'existing', description: 'Existing', completed: false, exported: true),
          ActionItemWithMetadata(id: 'rejected', description: 'Rejected', completed: false),
        ]);
    tasks.selectAllItems(tasks.actionItems);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Export · 4'));
    await tester.pumpAndSettle();
    expect(find.text('Exported 2 of 3 to Todoist\nOmi · Sync failed'), findsOneWidget);
    expect(find.text('Exported 3 to Todoist'), findsNothing);
    expect(tasks.selectedItems, {'task', 'rejected'});
    expect(tasks.actionItems.first.exported, isFalse);
    expect(tasks.actionItems[1].exported, isTrue);
    await tasks.forceRefreshActionItems();
    await tester.pumpAndSettle();
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(creates, ['task', 'saved', 'rejected', 'rejected']);
    expect(marks, ['task', 'saved', 'task', 'rejected']);
    expect(tasks.isSelectionMode, isFalse);
    expect(find.text('Exported 2 to Todoist'), findsOneWidget);
  });

  testWidgets('a late export cannot clear a replacement account selection or publish success', (tester) async {
    final pending = Completer<ExportResult>();
    final writes = <TaskIntegrationApp>[];
    final tasks =
        await pumpBar(tester, integrations(() async => status('todoist')), writes, export: (_, __) => pending.future);
    await tester.tap(find.text('Export · 1'));
    await tester.pump();
    expect(writes, [TaskIntegrationApp.todoist]);
    tasks.clearUserData();
    tasks.startSelectionWithItem('new-user-task');
    pending.complete(ExportResult.success);
    await tester.pumpAndSettle();
    expect(tasks.selectedItems, {'new-user-task'});
    expect(tasks.actionItems, isEmpty);
    expect(find.textContaining('Exported'), findsNothing);
  });

  testWidgets('retry cannot redirect a failed export to a newly selected destination', (tester) async {
    var target = 'todoist';
    final writes = <TaskIntegrationApp>[];
    final tasks = await pumpBar(tester, integrations(() async => status(target)), writes,
        export: (_, __) async => ExportResult.failed);
    await tester.tap(find.text('Export · 1'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Sync failed'), findsNothing);
    target = 'apple_reminders';
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(writes, [TaskIntegrationApp.todoist]);
    expect(tasks.selectedItems, {'task'});
    expect(find.text('Tasks can be exported to one app at a time.'), findsOneWidget);
  });

  testWidgets('retry does not export a replacement selection', (tester) async {
    final writes = <TaskIntegrationApp>[];
    final tasks = await pumpBar(tester, integrations(() async => status('todoist')), writes,
        export: (_, __) async => ExportResult.createdPendingSync);
    await tester.tap(find.text('Export · 1'));
    await tester.pumpAndSettle();
    tasks.endSelection();
    tasks.startSelectionWithItem('task');
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(writes, [TaskIntegrationApp.todoist]);
    expect(tasks.selectedItems, {'task'});
  });
}
