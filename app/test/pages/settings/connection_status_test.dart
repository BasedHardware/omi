import 'dart:async';

// A connected service that stopped working, or has nowhere to send tasks, never reads as connected.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/http/api/task_integrations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/asana_settings_page.dart';
import 'package:omi/pages/settings/clickup_settings_page.dart';
import 'package:omi/pages/settings/connection_row.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/services/integrations/asana_service.dart';
import 'package:omi/services/integrations/clickup_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../widgets/ui/ui_test_app.dart';

class _ClickUp extends Fake implements ClickUpService {
  @override
  Future<List<Map<String, dynamic>>> getWorkspaces() async => [
        {'id': 't1', 'name': 'Home'},
        {'id': 't2', 'name': 'Work'},
      ];
  @override
  Future<List<Map<String, dynamic>>> getSpaces(String teamId) async => [
        {'id': 's-$teamId', 'name': 'Space $teamId'},
      ];
  @override
  Future<List<Map<String, dynamic>>> getLists(String spaceId) async => [
        {'id': 'l1', 'name': 'Errands'},
      ];
  @override
  Future<bool> disconnect() async => true;
}

class _Asana extends Fake implements AsanaService {
  _Asana(this.workspaces);
  final List<String> workspaces;
  @override
  Future<List<Map<String, dynamic>>> getWorkspaces() async => [
        for (final name in workspaces) {'gid': name, 'name': name},
      ];
  @override
  Future<List<Map<String, dynamic>>> getProjects(String workspaceGid) async => [];
  @override
  Future<bool> disconnect() async => true;
}

class _TestEnv implements EnvFields {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

const _noClickUpList = {'connected': true, 'team_id': null, 'space_id': null, 'list_id': null};

void main() {
  /// A fake account: status reads return [apps], and saves change it.
  late Map<String, Map<String, dynamic>> apps;
  late String? defaultApp;
  late List<(String, Map<String, dynamic>)> saves;
  late int refusals;
  late int defaultFailures;

  /// Holds the answer to a save back while set.
  Completer<void>? saveAnswer;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    apps = {};
    defaultApp = null;
    saves = [];
    refusals = 0;
    defaultFailures = 0;
    saveAnswer = null;
  });

  TaskIntegrationProvider account({bool accept = true}) {
    final provider = TaskIntegrationProvider(
      supportsAppleReminders: false,
      fetchStatus: () async => TaskIntegrationsResponse(integrations: {...apps}, defaultApp: defaultApp),
      saveDetails: (key, details) async {
        if (!accept) {
          refusals++;
          return false;
        }
        saves.add((key, details));
        await saveAnswer?.future;
        apps[key] = {...?apps[key], ...details};
        return true;
      },
      setDefaultTaskIntegrationFn: (key) async {
        if (defaultFailures > 0) {
          defaultFailures--;
          return false;
        }
        defaultApp = key;
        return true;
      },
    );
    addTearDown(provider.dispose);
    return provider;
  }

  Future<void> pump(WidgetTester tester, TaskIntegrationProvider provider, Widget page) async {
    await pumpUi(tester, ChangeNotifierProvider.value(value: provider, child: page));
    await tester.pumpAndSettle();
  }

  test('each stored state reads as one status', () async {
    final provider = account();
    Future<ConnectionStatus> read(TaskIntegrationApp app, Map<String, dynamic>? stored) async {
      apps = {if (stored != null) app.key: stored};
      await provider.loadFromBackend(forceRefresh: true);
      expect(provider.isAppConnected(app), provider.statusOf(app) == ConnectionStatus.connected);
      return provider.statusOf(app);
    }

    for (final app in [
      TaskIntegrationApp.todoist,
      TaskIntegrationApp.asana,
      TaskIntegrationApp.clickup,
      TaskIntegrationApp.googleTasks,
    ]) {
      expect(await read(app, null), ConnectionStatus.notConnected, reason: app.key);
      expect(await read(app, {'connected': false}), ConnectionStatus.reconnect, reason: app.key);
      // An older server sends no ids. That is not proof that nothing is chosen.
      expect(await read(app, {'connected': true}), ConnectionStatus.connected, reason: app.key);
    }
    expect(await read(TaskIntegrationApp.clickup, _noClickUpList), ConnectionStatus.chooseList);
    expect(await read(TaskIntegrationApp.clickup, {..._noClickUpList, 'list_id': 'l1'}), ConnectionStatus.connected);
    expect(await read(TaskIntegrationApp.asana, {'connected': true, 'workspace_gid': null, 'project_gid': null}),
        ConnectionStatus.chooseList);
    expect(await read(TaskIntegrationApp.asana, {'connected': true, 'workspace_gid': 'w1', 'project_gid': null}),
        ConnectionStatus.connected);
    expect(await read(TaskIntegrationApp.googleTasks, {'connected': true, 'default_list_id': null}),
        ConnectionStatus.reconnect);
  });

  test('a fresh sign-in asks for a place unless the server names one', () async {
    Future<bool> named(TaskIntegrationApp app, Map<String, dynamic> stored) async {
      apps = {app.key: stored};
      final provider = account();
      await provider.refresh();
      return provider.namesDestination(app);
    }

    // An older server says only that the app is connected.
    expect(await named(TaskIntegrationApp.asana, {'connected': true}), isFalse);
    expect(await named(TaskIntegrationApp.clickup, {'connected': true}), isFalse);
    expect(await named(TaskIntegrationApp.clickup, _noClickUpList), isFalse);
    expect(await named(TaskIntegrationApp.asana, {'connected': true, 'workspace_gid': 'w1'}), isTrue);
    expect(await named(TaskIntegrationApp.clickup, {'connected': true, 'list_id': 'l1'}), isTrue);
  });

  test('tasks are not exported to an app with nowhere to put them', () async {
    apps = {'clickup': _noClickUpList};
    defaultApp = 'clickup';
    expect(await account().resolveExportTarget(), isNull);
  });

  testWidgets('a default app that stopped working offers Reconnect, not a check', (tester) async {
    apps = {
      'todoist': {'connected': false}
    };
    defaultApp = 'todoist';
    await pump(tester, account(), const TaskIntegrationsPage());
    expect(find.text('Needs attention'), findsOneWidget);
    await tester.tap(find.text('Reconnect'));
    await tester.pumpAndSettle();
    expect(find.text('Continue'), findsOneWidget);
  });

  testWidgets('a default app that was never connected says so and offers Connect', (tester) async {
    defaultApp = 'todoist';
    await pump(tester, account(), const TaskIntegrationsPage());
    expect(find.text('Not connected'), findsNWidgets(4));
    expect(find.text('Connect'), findsNWidgets(4));
  });

  testWidgets('signing in to ClickUp does not make it the default until a list is chosen', (tester) async {
    final provider = account();
    await pump(
      tester,
      provider,
      TaskIntegrationsPage(authenticate: (_) async {
        apps = {'clickup': _noClickUpList};
        return true;
      }),
    );
    await tester.tap(find.text('ClickUp'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Continue'));
    await tester.pumpAndSettle();
    expect(provider.statusOf(TaskIntegrationApp.clickup), ConnectionStatus.chooseList);
    expect(find.text('Choose a list'), findsOneWidget);
    expect(find.textContaining('Connected to ClickUp'), findsNothing);
    expect(defaultApp, isNull);
  });

  testWidgets('choosing a ClickUp list finishes connecting and makes it the default', (tester) async {
    apps = {'clickup': _noClickUpList};
    final provider = account();
    await pump(tester, provider, ClickUpSettingsPage(service: _ClickUp()));
    expect(find.text('Needs attention'), findsOneWidget);
    await tester.tap(find.text('Work'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Space t2'));
    await tester.pumpAndSettle();
    expect(saves, isEmpty);
    await tester.ensureVisible(find.text('Errands'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Errands'));
    await tester.pumpAndSettle();
    final (key, saved) = saves.single;
    expect(key, 'clickup');
    expect((saved['team_id'], saved['space_id'], saved['list_id']), ('t2', 's-t2', 'l1'));
    expect((saved['team_name'], saved['space_name'], saved['list_name']), ('Work', 'Space t2', 'Errands'));
    expect(defaultApp, 'clickup');
    expect(provider.isAppConnected(TaskIntegrationApp.clickup), isTrue);
  });

  testWidgets('opening ClickUp settings, or looking at another workspace, keeps the chosen list', (tester) async {
    apps = {
      'clickup': {'connected': true, 'team_id': 't1', 'space_id': 's-t1', 'list_id': 'l1'}
    };
    await pump(tester, account(), ClickUpSettingsPage(service: _ClickUp()));
    expect(find.text('Errands'), findsOneWidget);
    await tester.tap(find.text('Work'));
    await tester.pumpAndSettle();
    expect(saves, isEmpty);
  });

  testWidgets('a list the server did not save is not shown as chosen', (tester) async {
    apps = {
      'clickup': {'connected': true, 'team_id': 't1', 'space_id': 's-t1', 'list_id': null}
    };
    final provider = account(accept: false);
    await pump(tester, provider, ClickUpSettingsPage(service: _ClickUp()));
    await tester.ensureVisible(find.text('Errands'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Errands'));
    await tester.pumpAndSettle();
    expect(refusals, 1);
    expect(provider.statusOf(TaskIntegrationApp.clickup), ConnectionStatus.chooseList);
    expect(defaultApp, isNull);
    // Home and Space t1 stay chosen; Errands does not.
    expect(find.byIcon(Icons.check_circle), findsNWidgets(2));
  });

  testWidgets('a list that is saved but not made the default says so, stays chosen and tries again', (tester) async {
    apps = {
      'clickup': {'connected': true, 'team_id': 't1', 'space_id': 's-t1', 'list_id': null}
    };
    defaultFailures = 2;
    await pump(tester, account(), ClickUpSettingsPage(service: _ClickUp()));
    await tester.ensureVisible(find.text('Errands'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Errands'));
    await tester.pumpAndSettle();

    expect(saves.single.$2['list_id'], 'l1');
    expect(find.byIcon(Icons.check_circle), findsNWidgets(3), reason: 'the list stays chosen');
    expect(find.text('Connected to ClickUp'), findsNothing);
    const notDefault = "Your choice is saved, but ClickUp isn't getting your tasks yet.";
    expect(find.text(notDefault), findsOneWidget);

    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(find.text(notDefault), findsOneWidget, reason: 'a second failure says so too');
    expect(defaultApp, isNull);
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(defaultApp, 'clickup');
    expect(find.text('Connected to ClickUp'), findsOneWidget);
    expect(saves, hasLength(1));
  });

  const newList = {'connected': true, 'team_id': 't1', 'space_id': 's-t1', 'list_id': null};
  const todoist = {'connected': true};

  test('a first list that is saved late does not replace the app chosen meanwhile', () async {
    apps = {'clickup': newList, 'todoist': todoist};
    final provider = account();
    await provider.loadFromBackend();
    saveAnswer = Completer();
    final first = provider.saveDestination(TaskIntegrationApp.clickup, {'list_id': 'l1'});
    await provider.setSelectedApp(TaskIntegrationApp.todoist);
    saveAnswer!.complete();
    expect(await first, isTrue);
    expect(defaultApp, 'todoist');
    expect(provider.selectedApp, TaskIntegrationApp.todoist);
    expect(provider.owesDefault(TaskIntegrationApp.clickup), isFalse);
    expect(provider.statusOf(TaskIntegrationApp.clickup), ConnectionStatus.connected);
  });

  testWidgets('Try Again does nothing once another app was chosen', (tester) async {
    apps = {'clickup': newList, 'todoist': todoist};
    defaultFailures = 1;
    final provider = account();
    await pump(tester, provider, ClickUpSettingsPage(service: _ClickUp()));
    await tester.ensureVisible(find.text('Errands'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Errands'));
    await tester.pumpAndSettle();
    await provider.setSelectedApp(TaskIntegrationApp.todoist);
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(defaultApp, 'todoist');
    expect(find.text('Connected to ClickUp'), findsNothing);
  });

  test('saving a list sends the list alone, and does not bring a removed app back', () async {
    apps = {
      'clickup': {...newList, 'connected': true},
      'todoist': todoist,
    };
    final provider = account();
    await provider.loadFromBackend();
    await provider.saveDestination(TaskIntegrationApp.clickup, {'list_id': 'l1'});
    expect(saves.single.$2, {'list_id': 'l1'});
    expect(provider.getConnectionDetails('clickup'), {...newList, 'list_id': 'l1'});
  });

  test('an app removed while its list is being saved stays removed, and is not made the default', () async {
    apps = {'clickup': newList};
    final provider = account();
    await provider.loadFromBackend();
    saveAnswer = Completer();
    final saving = provider.saveDestination(TaskIntegrationApp.clickup, {'list_id': 'l1'});
    apps = {};
    await provider.loadFromBackend(forceRefresh: true);
    saveAnswer!.complete();
    await saving;
    expect(provider.statusOf(TaskIntegrationApp.clickup), ConnectionStatus.notConnected);
    expect(defaultApp, isNull);
  });

  test('the next save tries the default again, unless another app was chosen since', () async {
    const chosen = {'workspace_gid': 'w1'};
    apps = {
      'asana': {'connected': true, 'workspace_gid': null},
      'todoist': {'connected': true},
    };
    final provider = account();
    await provider.loadFromBackend();
    defaultFailures = 1;
    expect(await provider.saveDestination(TaskIntegrationApp.asana, chosen), isTrue);
    expect(provider.owesDefault(TaskIntegrationApp.asana), isTrue);
    expect(await provider.saveDestination(TaskIntegrationApp.asana, {'project_gid': 'p1'}), isTrue);
    expect(defaultApp, 'asana');

    apps['asana'] = {'connected': true, 'workspace_gid': null};
    await provider.loadFromBackend(forceRefresh: true);
    defaultFailures = 1;
    await provider.saveDestination(TaskIntegrationApp.asana, chosen);
    await provider.setSelectedApp(TaskIntegrationApp.todoist);
    await provider.saveDestination(TaskIntegrationApp.asana, {'project_gid': 'p2'});
    expect(defaultApp, 'todoist');
  });

  testWidgets('the only Asana workspace is chosen without asking; one of several is not', (tester) async {
    const unset = {'connected': true, 'workspace_gid': null, 'project_gid': null};
    apps = {'asana': unset};
    await pump(tester, account(), AsanaSettingsPage(key: UniqueKey(), service: _Asana(['w1', 'w2'])));
    expect(saves, isEmpty);

    await pump(tester, account(), AsanaSettingsPage(key: UniqueKey(), service: _Asana(['w1'])));
    expect(saves.single.$2['workspace_gid'], 'w1');
    expect(defaultApp, 'asana');
  });

  testWidgets('opening Asana settings keeps the chosen workspace and project', (tester) async {
    apps = {
      'asana': {'connected': true, 'workspace_gid': 'w2', 'project_gid': 'p1'}
    };
    await pump(tester, account(), AsanaSettingsPage(service: _Asana(['w1', 'w2'])));
    expect(saves, isEmpty);
  });

  test('a phone calendar whose access was turned off needs attention', () async {
    var allowed = false;
    final provider = IntegrationProvider(
      fetchStatus: (key) async => IntegrationResponse(appKey: key, connected: true),
      persistPref: (_, __) async {},
      readCalendarPermission: () async => allowed,
    );
    addTearDown(provider.dispose);
    await provider.loadFromBackend();
    expect(provider.statusOf(IntegrationApp.deviceCalendar), ConnectionStatus.reconnect);
    expect(provider.statusOf(IntegrationApp.appleHealth), ConnectionStatus.connected);
    allowed = true;
    await provider.loadFromBackend(forceRefresh: true);
    expect(provider.statusOf(IntegrationApp.deviceCalendar), ConnectionStatus.connected);
  });

  test('Google Calendar status comes from the read that knows about a dead sign-in', () async {
    PlatformManager.initializeForLocalHarness();
    Env.init(_TestEnv());
    final overrides = HttpOverrides.current;
    HttpOverrides.global = null;
    addTearDown(() => HttpOverrides.global = overrides);
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    addTearDown(() => server.close(force: true));
    final paths = <String>[];
    server.listen((request) {
      paths.add(request.uri.path);
      request.response
        ..headers.contentType = ContentType.json
        ..write(jsonEncode({
          'connected': true,
          'onboarding_completed': true,
          'needs_reconnect': true,
          'reauth_reason': 'invalid_grant',
          'state': 'needs_reconnect',
        }))
        ..close();
    });
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
    addTearDown(Env.clearApiBaseUrlOverrideForTesting);
    final status = await getIntegration('google_calendar');
    expect(paths, ['/v1/calendar/onboarding/status']);
    expect((status!.connected, status.needsReconnect), (false, true));
  });
}
