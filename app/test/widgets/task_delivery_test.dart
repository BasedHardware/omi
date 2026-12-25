import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api_result.dart' show ApiRequest;
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/http/action_items_api_contract.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/action_items/action_items_page.dart';
import 'package:omi/pages/action_items/widgets/action_item_form_sheet.dart';
import 'package:omi/pages/action_items/widgets/task_projects_sheet.dart';
import 'package:omi/backend/http/api/task_projects.dart';
import 'package:omi/backend/schema/schema.dart' show ActionItemWithMetadata;
import 'package:omi/pages/conversation_detail/widgets/summary_task_recovery.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

import '../../integration_test/support/task_delivery_fixture.dart';
import '../helpers/private_cloud_sync_auth_fixture.dart';

const _projectId = 'workstream_9f9e3bba9cc06bd604ee67d227ec438c';

class _LoadedIntegrations extends TaskIntegrationProvider {
  @override
  bool get hasLoaded => true;
  @override
  Future<void> loadFromBackend(
      {bool silent = false, bool forceRefresh = false, bool refreshApplePermission = true}) async {}
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'account-a'});
    await SharedPreferencesUtil.init();
    Env.overrideApiBaseUrl('http://127.0.0.1:18965/');
  });
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  Future<void> pump(WidgetTester tester, ActionItemsProvider provider, Widget child,
      {Locale locale = const Locale('en'), double scale = 1}) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<ActionItemsProvider>.value(value: provider),
        ChangeNotifierProvider(create: (_) => GoalsProvider()),
        ChangeNotifierProvider<TaskIntegrationProvider>(create: (_) => _LoadedIntegrations()),
      ],
      child: MaterialApp(
        locale: locale,
        theme: buildOmiTheme(brightness: Brightness.dark),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (context, child) =>
            MediaQuery(data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(scale)), child: child!),
        home: Scaffold(body: child),
      ),
    ));
    await tester.pumpAndSettle();
  }

  testWidgets('background suggestions stay hidden and loaded completed matches appear on the next frame',
      (tester) async {
    final fixture = TaskDeliveryFixture()..rejected = true;
    final gate = Completer<void>();
    final provider = createProductionActionItemsProvider(send: (request) async {
      if (request.url.contains('/v1/candidates')) await gate.future;
      if (request.url.contains('/v1/action-items')) {
        return fixture.response({
          'action_items': [
            fixture.task,
            {...fixture.task, 'id': 'done', 'description': 'Completed fixture', 'completed': true}
          ],
          'has_more': false,
        });
      }
      return fixture.send(request);
    });
    addTearDown(provider.dispose);
    await provider.ensureLoaded();
    await pump(tester, provider, const ActionItemsPage());
    expect(find.byKey(const ValueKey('task_suggestions')), findsNothing);
    final before = tester.getTopLeft(find.text(TaskDeliveryFixture.description));
    gate.complete();
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(find.text(TaskDeliveryFixture.description)), before);
    await tester.enterText(find.byType(EditableText), 'fixture');
    await tester.pump();
    expect(find.text('Completed fixture'), findsOneWidget);
    expect(find.text('Completed'), findsOneWidget);
    expect(find.text(TaskDeliveryFixture.description), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('draft projects wait for Save and a failed project never asks to submit the task twice', (tester) async {
    final fixture = TaskDeliveryFixture();
    var tasksCreated = 0;
    var projectsAttempted = 0;
    final provider = ActionItemsProvider(
        actionItemsApi: ActionItemsApi(baseUrl: 'http://fixture.invalid/', send: fixture.send),
        projectsApi: TaskProjectsApi(
            auth: PrivateCloudSyncAuthFixture().service,
            send: (request) async {
              final path = Uri.parse(request.url).path;
              if (path == '/v1/entities') return fixture.response({'entities': []});
              if (path == '/v1/workstreams/$_projectId') {
                return fixture.response({'detail': 'Workflow resource not found'}, 404);
              }
              if (path == '/v1/work-intents') {
                projectsAttempted++;
                expect(jsonDecode(request.body), {'origin': 'task', 'title': 'Orchid', 'task_id': 'synthetic-task'});
                return http.Response('{}', 409);
              }
              return fixture.send(request);
            }),
        createActionItemRequest: (
            {required description, dueAt, conversationId, completed = false, idempotencyKey, workstreamId}) async {
          tasksCreated++;
          expect(workstreamId, isNull);
          return ActionItemWithMetadata(id: 'synthetic-task', description: description, completed: false);
        });
    addTearDown(provider.dispose);
    await pump(
        tester,
        provider,
        Builder(
            builder: (context) =>
                TextButton(onPressed: () => showActionItemFormSheet(context), child: const Text('Create'))));
    await tester.tap(find.text('Create'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'Write notes');
    await tester.pump();
    await tester.tap(find.text('No project'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('New Project'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextFormField), 'Orchid');
    await tester.pump();
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(find.text('Orchid'), findsOneWidget);
    expect(tasksCreated, 0);
    expect(projectsAttempted, 0);
    await tester.tap(find.byKey(const Key('task_save_button')));
    await tester.pumpAndSettle();
    expect(tasksCreated, 1);
    expect(projectsAttempted, 1);
    expect(provider.actionItems.single.description, 'Write notes');
    expect(find.byType(ActionItemFormSheet), findsNothing);
    expect(find.textContaining('Task created. Couldn’t create a new project'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('saving a new task again after a lost answer resends the same key, edited text a new one',
      (tester) async {
    final keys = <String?>[];
    final provider = ActionItemsProvider(createActionItemRequest: (
        {required description, dueAt, conversationId, completed = false, idempotencyKey, workstreamId}) async {
      keys.add(idempotencyKey);
      return null;
    });
    addTearDown(provider.dispose);
    await pump(
        tester,
        provider,
        Builder(
            builder: (context) =>
                TextButton(onPressed: () => showActionItemFormSheet(context), child: const Text('Create'))));
    await tester.tap(find.text('Create'));
    await tester.pumpAndSettle();
    for (final text in ['Write notes', 'Write notes', 'Write more notes']) {
      await tester.enterText(find.byType(TextField), text);
      await tester.pump();
      await tester.tap(find.byKey(const Key('task_save_button')));
      await tester.pumpAndSettle();
    }
    expect(keys, hasLength(3));
    expect(keys.first, isNotNull);
    expect(keys[1], keys[0]);
    expect(keys[2], isNot(keys[0]));
  });

  for (final failFirst in [false, true]) {
    testWidgets('Projects creates a first task once, retry project: $failFirst', (tester) async {
      final fixture = TaskDeliveryFixture();
      var tasksCreated = 0;
      var projectsCreated = 0;
      var attempts = 0;
      Future<http.Response> send(ApiRequest request) async {
        final path = Uri.parse(request.url).path;
        if (path == '/v1/entities') {
          return fixture.response({
            'entities': [
              if (projectsCreated > 0) {'entity_id': _projectId, 'type': 'project', 'name': 'Orchid'}
            ]
          });
        }
        if (path == '/v1/workstreams/$_projectId') {
          return fixture.response({'detail': 'Workflow resource not found'}, 404);
        }
        if (path == '/v1/work-intents') {
          expect(jsonDecode(request.body), {'origin': 'task', 'title': 'Orchid', 'task_id': 'synthetic-task'});
          attempts++;
          if (failFirst && attempts == 1) return http.Response('{}', 409);
          projectsCreated++;
          return fixture.response({'task_id': 'synthetic-task', 'workstream_id': _projectId});
        }
        if (path == '/v1/action-items/synthetic-task') {
          return fixture.response({...fixture.task, 'workstream_id': _projectId});
        }
        return fixture.send(request);
      }

      final provider = ActionItemsProvider(
          projectsApi: TaskProjectsApi(auth: PrivateCloudSyncAuthFixture().service, send: send),
          actionItemsApi: ActionItemsApi(baseUrl: 'http://fixture.invalid/', send: send),
          createActionItemRequest: (
              {required description, dueAt, conversationId, completed = false, idempotencyKey, workstreamId}) async {
            tasksCreated++;
            expect(description, 'Send notes');
            return ActionItemWithMetadata(id: 'synthetic-task', description: description, completed: false);
          });
      addTearDown(provider.dispose);
      await pump(
          tester,
          provider,
          Builder(
              builder: (context) =>
                  TextButton(onPressed: () => showTaskProjects(context), child: const Text('Manage'))));
      await tester.tap(find.text('Manage'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('New Project'));
      await tester.pumpAndSettle();
      expect(find.text('Project name'), findsOneWidget);
      expect(find.text('First task'), findsOneWidget);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(tasksCreated, 0);
      expect(projectsCreated, 0);
      await tester.tap(find.text('New Project'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('project_name_field')), 'Orchid');
      await tester.enterText(find.byKey(const ValueKey('project_first_task_field')), 'Send notes');
      await tester.pump();
      expect(tasksCreated, 0);
      expect(projectsCreated, 0);
      await tester.tap(find.text('Create Project'));
      await tester.pumpAndSettle();
      if (failFirst) {
        expect(find.text('Task saved. Try again to finish creating the project.'), findsOneWidget);
        expect(find.text('Orchid'), findsOneWidget);
        await tester.tap(find.byKey(const Key('project_submit')));
        await tester.pumpAndSettle();
      }
      expect(attempts, failFirst ? 2 : 1);
      expect(tasksCreated, 1);
      expect(projectsCreated, 1);
      expect(provider.projects[_projectId]?.name, 'Orchid');
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('Projects lets the user replace a detached anchor without reattaching or creating a task', (t) async {
    final fixture = TaskDeliveryFixture();
    const other = 'workstream_827795ce399185e5c7b58add74827679';
    final writes = <String>[];
    final fresh = {...fixture.task, 'id': 'another-task', 'description': 'Fresh first task'};
    Future<http.Response> send(ApiRequest request) async {
      final path = Uri.parse(request.url).path;
      if (request.method != 'GET') writes.add('${request.method} $path');
      switch (path) {
        case '/v1/action-items':
          return fixture.response({
            'action_items': [fixture.task, fresh],
            'has_more': false
          });
        case '/v1/entities':
          return fixture.response({
            'entities': [
              if (writes.isNotEmpty) {'entity_id': other, 'type': 'project', 'name': 'Orchid'}
            ]
          });
        case '/v1/workstreams/$_projectId':
          return fixture.response({
            'workstream': {'workstream_id': _projectId, 'title': 'Old name', 'status': 'open'},
            'tasks': [],
          });
        case '/v1/workstreams/$other':
          return fixture.response({'detail': 'Workflow resource not found'}, 404);
        case '/v1/work-intents':
          expect(jsonDecode(request.body)['task_id'], 'another-task');
          return fixture.response({'task_id': 'another-task', 'workstream_id': other});
        case '/v1/action-items/another-task':
          return fixture.response({...fresh, 'workstream_id': other});
        default:
          return fixture.send(request);
      }
    }

    final provider = ActionItemsProvider(
      projectsApi: TaskProjectsApi(auth: PrivateCloudSyncAuthFixture().service, send: send),
      actionItemsApi: ActionItemsApi(baseUrl: 'http://fixture.invalid/', send: send),
      createActionItemRequest: (
          {required description, dueAt, conversationId, completed = false, idempotencyKey, workstreamId}) async {
        writes.add('unexpected new task');
        return null;
      },
    );
    addTearDown(provider.dispose);
    await provider.ensureLoaded();
    await pump(
        t,
        provider,
        Builder(
            builder: (context) => TextButton(onPressed: () => showTaskProjects(context), child: const Text('Manage'))));
    Future<void> tap(Finder target) async {
      await t.tap(target);
      await t.pumpAndSettle();
    }

    Future<void> choose(String task) async {
      await tap(find.text('Choose an existing task'));
      await tap(find.text(task));
      await tap(find.text('Use this task'));
      await tap(find.byKey(const Key('project_submit')));
    }

    await tap(find.text('Manage'));
    await tap(find.text('New Project'));
    await t.enterText(find.byKey(const ValueKey('project_name_field')), 'Orchid');
    await t.pump();
    await choose(TaskDeliveryFixture.description);
    expect(writes, isEmpty);
    expect(find.textContaining('Couldn’t create a new project'), findsOneWidget);
    await tap(find.byTooltip('Clear selection'));
    await choose('Fresh first task');
    expect(writes, ['POST /v1/work-intents']);
    expect(provider.projects[other]?.name, 'Orchid');
    expect(provider.actionItems.firstWhere((task) => task.id == 'synthetic-task').workstreamId, isNull);
  });

  testWidgets('a reused anchor prevents both project creation and task edits on Save', (t) async {
    final fixture = TaskDeliveryFixture()..accepted = true;
    var writes = 0;
    var lookups = 0;
    Future<http.Response> send(ApiRequest request) async {
      final path = Uri.parse(request.url).path;
      if (request.method != 'GET') writes++;
      if (path == '/v1/entities') return fixture.response({'entities': []});
      if (path == '/v1/workstreams/$_projectId') {
        lookups++;
        return fixture.response({
          'workstream': {'workstream_id': _projectId, 'title': 'Renamed', 'status': 'archived'},
          'tasks': [],
        });
      }
      return fixture.send(request);
    }

    final provider = ActionItemsProvider(
      projectsApi: TaskProjectsApi(auth: PrivateCloudSyncAuthFixture().service, send: send),
      actionItemsApi: ActionItemsApi(baseUrl: 'http://fixture.invalid/', send: send),
      updateActionItemRequest: (id, {description, completed, dueAt}) async {
        writes++;
        return null;
      },
    );
    addTearDown(provider.dispose);
    await provider.ensureLoaded();
    await pump(
        t,
        provider,
        Builder(
            builder: (context) => TextButton(
                onPressed: () => showActionItemFormSheet(context, actionItem: provider.actionItems.first),
                child: const Text('Edit'))));
    await t.tap(find.text('Edit'));
    await t.pumpAndSettle();
    await t.enterText(find.byType(TextField), 'Unsaved edit');
    await t.tap(find.byKey(const Key('task_project_picker')));
    await t.pumpAndSettle();
    await t.tap(find.text('New Project'));
    await t.pumpAndSettle();
    await t.enterText(find.byKey(const ValueKey('project_name_field')), 'Orchid');
    await t.pump();
    await t.tap(find.byKey(const Key('project_submit')));
    await t.pumpAndSettle();
    expect(find.text('Orchid'), findsOneWidget);
    expect(lookups, 0);
    expect(writes, 0);
    expect(provider.actionItems.first.workstreamId, isNull);
    await t.tap(find.byKey(const Key('task_save_button')));
    await t.pumpAndSettle();
    expect(lookups, 1);
    expect(writes, 0);
    expect(provider.actionItems.first.workstreamId, isNull);
    expect(provider.actionItems.first.description, TaskDeliveryFixture.description);
    expect(find.text('Unsaved edit'), findsOneWidget);
    expect(find.textContaining('Couldn’t create a new project'), findsOneWidget);
    expect(find.text('Orchid'), findsOneWidget);
  });

  testWidgets('Projects manages existing workstreams, including archive and restore', (tester) async {
    final fixture = TaskDeliveryFixture()..accepted = true;
    var status = 'open';
    final provider = createProductionActionItemsProvider(send: (request) async {
      final path = Uri.parse(request.url).path;
      if (path == '/v1/entities') {
        return fixture.response({
          'entities': [
            {'entity_id': 'p', 'type': 'project', 'name': 'Orchid'}
          ]
        });
      }
      if (path == '/v1/workstreams/p') {
        if (request.method == 'PATCH') status = jsonDecode(request.body)['status'] as String;
        final row = {'workstream_id': 'p', 'title': 'Orchid', 'status': status};
        return fixture.response(request.method == 'GET' ? {'workstream': row} : row);
      }
      return fixture.send(request);
    });
    addTearDown(provider.dispose);
    await provider.ensureLoaded();
    await pump(tester, provider, const ActionItemsPage());
    await tester.tap(find.byKey(const ValueKey('tasks_projects_entry')));
    await tester.pumpAndSettle();
    for (final action in ['Archive Project', 'Restore Project']) {
      await tester.tap(find.byKey(const ValueKey('project_menu_p')));
      await tester.pumpAndSettle();
      await tester.tap(find.text(action));
      await tester.pumpAndSettle();
      expect(status, action.startsWith('Archive') ? 'archived' : 'open');
      expect(provider.archivedProjects.contains('p'), status == 'archived');
    }
    expect(tester.takeException(), isNull);
  });

  for (final language in ['pt', 'ar']) {
    testWidgets('Task filters fit large text in $language', (tester) async {
      final fixture = TaskDeliveryFixture()..accepted = true;
      final provider = createProductionActionItemsProvider(send: fixture.send);
      addTearDown(provider.dispose);
      await provider.ensureLoaded();
      await pump(tester, provider, const ActionItemsPage(), locale: Locale(language), scale: 2);
      expect(find.byKey(const ValueKey('tasks_projects_entry')), findsOneWidget);
      expect(tester.takeException(), isNull);
      await tester.enterText(find.byType(EditableText).first, 'orchid');
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('tasks_search_cancel')), findsOneWidget);
    });
  }

  testWidgets('empty Tasks offers approval and displays exactly one saved task', (tester) async {
    final fixture = TaskDeliveryFixture();
    final provider = createProductionActionItemsProvider(send: fixture.send);
    addTearDown(provider.dispose);
    await provider.ensureLoaded();
    await pump(tester, provider, const ActionItemsPage());
    expect(find.byKey(const ValueKey('task_suggestions')), findsOneWidget);
    expect(fixture.acceptCalls, 0);
    expect(provider.actionItems, isEmpty);
    await tester.tap(find.byKey(const ValueKey('accept_task_synthetic-candidate')));
    await tester.pumpAndSettle();
    expect(provider.actionItems.single.id, 'synthetic-task');
    expect(find.text(TaskDeliveryFixture.description), findsOneWidget);
    expect(find.byKey(const ValueKey('task_suggestions')), findsNothing);
    expect(tester.takeException(), isNull);
  });

  for (final locale in [const Locale('pt'), const Locale('ar')]) {
    testWidgets('review controls wrap at 200% text in ${locale.languageCode}', (tester) async {
      final fixture = TaskDeliveryFixture()..failHydration = true;
      final provider = createProductionActionItemsProvider(send: fixture.send);
      addTearDown(provider.dispose);
      await provider.ensureLoaded();
      await pump(tester, provider, const ActionItemsPage(), locale: locale, scale: 2);
      await tester.tap(find.byKey(const ValueKey('accept_task_synthetic-candidate')));
      await tester.pumpAndSettle();
      expect(provider.suggestions!.saved('synthetic-candidate'), isTrue);
      expect(find.byKey(const ValueKey('dismiss_task_synthetic-candidate')), findsNothing);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('project suggestions show their context before approving the anchor task', (tester) async {
    final fixture = TaskDeliveryFixture()..projectSuggestion = true;
    final provider = createProductionActionItemsProvider(send: fixture.send);
    addTearDown(provider.dispose);
    await provider.ensureLoaded();
    await pump(tester, provider, const ActionItemsPage(), locale: const Locale('pt'), scale: 2);
    expect(find.text('Project launch'), findsOneWidget);
    expect(find.text('Share the agreed launch notes'), findsOneWidget);
    expect(fixture.acceptCalls, 0);
    await tester.tap(find.byKey(const ValueKey('accept_task_synthetic-candidate')));
    await tester.pumpAndSettle();
    expect(provider.actionItems.single.id, 'synthetic-task');
    expect(tester.takeException(), isNull);
  });

  testWidgets('old desktop summary has explicit recovery; phone summaries have no second writer', (tester) async {
    final fixture = TaskDeliveryFixture();
    final provider = createProductionActionItemsProvider(send: fixture.send);
    addTearDown(provider.dispose);
    await provider.ensureLoaded();
    ServerConversation conversation(ConversationSource source) => ServerConversation(
          id: 'synthetic-conversation',
          createdAt: DateTime.utc(2026, 9, 1),
          source: source,
          status: ConversationStatus.completed,
          transcriptSegments: [],
          structured: Structured('Project notes', '')..actionItems = [ActionItem(TaskDeliveryFixture.description)],
        );
    await pump(tester, provider, SummaryTaskRecovery(conversation: conversation(ConversationSource.phone)));
    expect(find.byKey(const ValueKey('summary_add_tasks')), findsNothing);
    expect(fixture.requests.where((r) => r.method == 'POST'), isEmpty);
    await pump(tester, provider, SummaryTaskRecovery(conversation: conversation(ConversationSource.desktop)));
    await tester.tap(find.byKey(const ValueKey('summary_add_tasks')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('summary_add_task_0')));
    await tester.pumpAndSettle();
    expect(provider.actionItems.single.id, 'synthetic-task');
    expect(fixture.acceptCalls, 1);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Portuguese Settings search opens Task Integrations with zero tasks', (tester) async {
    final fixture = TaskDeliveryFixture();
    final provider = createProductionActionItemsProvider(send: fixture.send);
    addTearDown(provider.dispose);
    await provider.ensureLoaded();
    await pump(
        tester,
        provider,
        Builder(
            builder: (context) => TextButton(
                  onPressed: () {
                    final result = searchSettings(context.l10n, context.l10n.taskIntegrations,
                        const SettingsSearchScope(deviceConnected: false, supportLinks: true, android: false));
                    openSettingsDestination(context, result.first.destination);
                  },
                  child: const Text('Search fixture'),
                )),
        locale: const Locale('pt'));
    await tester.tap(find.text('Search fixture'));
    await tester.pumpAndSettle();
    expect(find.byType(TaskIntegrationsPage), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  for (final cached in [false, true]) {
    testWidgets('summary recovery uses stored row 3 after skipped rows (cached: $cached)', (tester) async {
      final fixture = TaskDeliveryFixture()..expectedSummaryIndex = 3;
      final provider = createProductionActionItemsProvider(send: fixture.send);
      addTearDown(provider.dispose);
      await provider.ensureLoaded();
      var conversation = ServerConversation(
        id: 'synthetic-conversation',
        createdAt: DateTime.utc(2026, 9, 1),
        source: ConversationSource.desktop,
        status: ConversationStatus.completed,
        transcriptSegments: [],
        structured: Structured.fromJson({
          'title': 'Project notes',
          'overview': '',
          'action_items': [
            '',
            null,
            {'description': 'Bad date', 'completed': false, 'due_at': 'bad-date'},
            {'description': TaskDeliveryFixture.description, 'completed': false},
            {'description': 'Already completed', 'completed': true},
          ],
        }),
      );
      if (cached) conversation = ServerConversation.fromJson(jsonDecode(jsonEncode(conversation.toJson())));
      await pump(tester, provider, SummaryTaskRecovery(conversation: conversation));
      await tester.tap(find.byKey(const ValueKey('summary_add_tasks')));
      await tester.pumpAndSettle();
      expect(find.text('Already completed'), findsNothing);
      await tester.tap(find.byKey(const ValueKey('summary_add_task_3')));
      await tester.pumpAndSettle();
      expect(provider.actionItems.single.id, 'synthetic-task');
      final prepared = fixture.requests.singleWhere((r) => r.url.endsWith('/from-conversation'));
      expect(jsonDecode(prepared.body)['action_item_index'], 3);
      final accepted = fixture.requests.singleWhere((r) => r.url.endsWith('/accept'));
      expect(jsonDecode(accepted.body)['summary_item']['action_item_index'], 3);
      expect(tester.takeException(), isNull);
    });
  }
}
