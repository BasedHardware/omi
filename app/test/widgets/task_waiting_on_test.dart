/// A task someone else promised to deliver says who it waits on, on the Tasks list, and only when
/// the server sent a name. The name survives the list's own in-place edits.
/// With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PR evidence PNG.
library;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/env/env.dart';
import 'package:omi/env/environment_profile.dart';
import 'package:omi/pages/action_items/action_items_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/render_shells.dart';
import '../support/surface_render.dart';

class _LoadedTaskIntegrationProvider extends TaskIntegrationProvider {
  @override
  bool get hasLoaded => true;
}

Map<String, dynamic> _json(String id, String description, [Map<String, dynamic> extra = const {}]) =>
    {'id': id, 'description': description, 'completed': false, ...extra};

ActionItemWithMetadata _promisedTask() => ActionItemWithMetadata.fromJson(
      _json('t1', 'Get the quote from Sales Lead', {'owner': 'other', 'waiting_on': 'Sales Lead'}),
    );

ActionItemsProvider _provider(List<ActionItemWithMetadata> tasks) => ActionItemsProvider(
      getActionItems: ({
        int limit = 100,
        int offset = 0,
        bool? completed,
        String? conversationId,
        DateTime? startDate,
        DateTime? endDate,
        DateTime? dueStartDate,
        DateTime? dueEndDate,
      }) async =>
          ActionItemsResponse(actionItems: tasks),
      updateDueDateRequest: (id, {dueAt, clearDueAt = false}) async =>
          tasks.singleWhere((t) => t.id == id).copyWith(dueAt: dueAt),
    );

void main() {
  setUpAll(loadSurfaceRenderFonts);
  setUp(() async {
    PlatformManager.initializeForLocalHarness();
    Env.overrideApiBaseUrl(AppEnvironmentProfile.localDev.defaultApiBaseUrl);
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  test('the name is read when sent, absent from an older payload, and kept by copyWith', () {
    final promised = _promisedTask();
    expect(promised.waitingOn, 'Sales Lead');
    expect(promised.copyWith(completed: true).waitingOn, 'Sales Lead');
    expect(promised.copyWith(owner: 'user').waitingOn, isNull);
    expect(ActionItemWithMetadata.fromJson(promised.toJson()).waitingOn, 'Sales Lead');
    expect(ActionItemWithMetadata.fromJson(_json('t2', 'Buy milk')).waitingOn, isNull);
  });

  test('changing or clearing the due date keeps the promise while the server replies', () async {
    final task = _promisedTask();
    final provider = _provider([task]);
    addTearDown(provider.dispose);
    await provider.ensureLoaded();

    for (final due in [DateTime.utc(2030, 1, 2), null]) {
      final saved = provider.updateActionItemDueDate(provider.actionItems.single, due);
      final pending = provider.actionItems.single;
      expect(pending.dueAt, due);
      expect(pending.owner, 'other');
      expect(pending.waitingOn, 'Sales Lead');
      expect(await saved, isTrue);
    }
  });

  testWidgets('only the promised task shows who it waits on', (tester) async {
    final tasks = [
      _promisedTask(),
      ActionItemWithMetadata.fromJson(_json('t2', 'Buy milk')),
      ActionItemWithMetadata.fromJson(_json('t3', 'Call the bank', {'waiting_on': '  '})),
    ];
    final provider = _provider(tasks);
    addTearDown(provider.dispose);
    await pumpRenderApp(
      tester,
      const Scaffold(body: ActionItemsPage()),
      includeDefaultProviders: false,
      providers: [
        ChangeNotifierProvider<ActionItemsProvider>.value(value: provider),
        ChangeNotifierProvider<GoalsProvider>.value(value: GoalsProvider()),
        ChangeNotifierProvider<TaskIntegrationProvider>.value(value: _LoadedTaskIntegrationProvider()),
      ],
    );
    await provider.ensureLoaded();
    await tester.pumpAndSettle();

    expect(find.text('Buy milk'), findsOneWidget);
    expect(find.text('Waiting on Sales Lead'), findsOneWidget);
    expect(find.textContaining('Waiting on'), findsOneWidget);
    await captureRenderFrame(tester, 'tasks-waiting-on');
  });
}
