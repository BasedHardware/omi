// Connection rows in Settings, drawn in light, dark and large text on a small phone.
// Write the PNGs with `--dart-define=OMI_RENDER_OUTPUT=<dir>`.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/http/api/task_integrations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/settings/integration_settings_page.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';

import '../../helpers/render_shells.dart';
import 'connect_agent/connect_agent_fixture.dart' show FakeAgentBackend;

class _InertAddApp extends AddAppProvider {
  @override
  Future init({bool presetForConversationAnalysis = false, bool presetExternalIntegration = false}) async {}
}

class _NoChatApps extends MessagingChannelsProvider {
  _NoChatApps() : super(readLocalFlag: (_) => false);
  @override
  Future<void> load() async {}
}

const _unset = {'connected': true, 'team_id': null, 'space_id': null, 'list_id': null};

TaskIntegrationProvider _tasks(Map<String, dynamic> apps, String defaultApp) => TaskIntegrationProvider(
      supportsAppleReminders: false,
      fetchStatus: () async => TaskIntegrationsResponse(integrations: apps, defaultApp: defaultApp),
    );

IntegrationProvider _services() => IntegrationProvider(
      fetchStatus: (key) async => IntegrationResponse(
        appKey: key,
        connected: key == IntegrationApp.appleHealth.key || key == IntegrationApp.deviceCalendar.key,
        needsReconnect: key == IntegrationApp.googleCalendar.key,
      ),
      persistPref: (_, __) async {},
      readCalendarPermission: () async => true,
    );

final _scenes = <String, (Widget, TaskIntegrationProvider Function())>{
  'integrations_calendar_stopped': (
    IntegrationsPage(service: FakeAgentBackend().service()),
    () => _tasks({}, 'google_tasks')
  ),
  'task_apps_need_attention': (
    const TaskIntegrationsPage(),
    () => _tasks({
          'clickup': _unset,
          'todoist': {'connected': false},
          'asana': {'connected': true, 'workspace_gid': '1', 'project_gid': null},
        }, 'clickup'),
  ),
  'task_default_expired': (
    const TaskIntegrationsPage(),
    () => _tasks({
          'todoist': {'connected': false},
          'google_tasks': {'connected': true, 'default_list_id': '1'},
        }, 'todoist'),
  ),
  'task_default_never_connected': (const TaskIntegrationsPage(), () => _tasks({}, 'google_tasks')),
  'clickup_settings_without_list': (
    IntegrationSettingsPage(appName: 'ClickUp', appKey: 'clickup', disconnectService: () async => true),
    () => _tasks({'clickup': _unset}, 'clickup'),
  ),
};

void main() {
  setUpAll(loadFonts);

  for (final MapEntry(key: name, value: (page, tasks)) in _scenes.entries) {
    for (final (look, brightness, size, scale) in [
      ('light', Brightness.light, defaultRenderViewport, 1.0),
      ('dark', Brightness.dark, defaultRenderViewport, 1.0),
      ('large_text', Brightness.light, const Size(320, 568), 2.0),
    ]) {
      testWidgets('$name $look', (tester) async {
        SharedPreferences.setMockInitialValues({});
        await SharedPreferencesUtil.init();
        tester.platformDispatcher.textScaleFactorTestValue = scale;
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        final provider = tasks();
        await provider.loadFromBackend();
        await pumpRenderApp(
          tester,
          page,
          brightness: brightness,
          viewport: size,
          includeDefaultProviders: false,
          settleFrames: 20,
          providers: [
            ChangeNotifierProvider<TaskIntegrationProvider>.value(value: provider),
            ChangeNotifierProvider<IntegrationProvider>.value(value: _services()),
            ChangeNotifierProvider<AppProvider>.value(
              value: AppProvider()
                ..retrieveAppsGroupedOverride = (() async => [])
                ..getEnabledAppsOverride = (() async => const [])
                ..retrievePopularAppsOverride = (() async => []),
            ),
            ChangeNotifierProvider<AddAppProvider>(create: (_) => _InertAddApp()),
            ChangeNotifierProvider(create: (_) => HomeProvider()),
            ChangeNotifierProvider<MessagingChannelsProvider>(create: (_) => _NoChatApps()),
          ],
        );
        await captureRenderFrame(tester, '${name}_$look', pixelRatio: 2);
      }, variant: const TargetPlatformVariant({TargetPlatform.iOS}));
    }
  }
}
