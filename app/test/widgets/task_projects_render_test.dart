// Exercise real task and project controls with fictional data in the mobile Home shell.
// Set OMI_RENDER_OUTPUT to capture a visual review without connecting an account.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/http/action_items_api_contract.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/action_items/action_items_page.dart';
import 'package:omi/pages/action_items/widgets/action_item_form_sheet.dart';
import 'package:omi/pages/action_items/widgets/task_selection_action_bar.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import '../../integration_test/visual_audit/scenarios/capture.dart' show AuditCaptureProvider, AuditLive;
import '../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../../integration_test/support/task_delivery_fixture.dart';
import '../helpers/render_shells.dart';

const titles = [
  'Send the launch brief to the design team',
  'Book a room for the spring workshop',
  'Pick up coffee beans',
  'Check the revised launch dates with Maya and send the timeline to the rest of the team',
  'Rehearse the product demo',
  'Renew the studio lease',
  'Review the new workshop agenda',
  'Return the library books',
  'Schedule the studio walkthrough',
  'Print the welcome cards',
  'Compare quotes for the kitchen renovation',
  'Ask Leo about the new packaging',
  'Buy train tickets for Friday',
  'Prepare the first draft of the launch email',
];

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    Env.overrideApiBaseUrl('http://127.0.0.1:18965/');
  });
  tearDown(Env.clearApiBaseUrlOverrideForTesting);
  Future<ActionItemsProvider> render(WidgetTester t,
      {bool empty = false, bool light = false, bool paged = false}) async {
    var pageAttempts = 0;
    final f = TaskDeliveryFixture()..rejected = true;
    final names = ['Spring launch', 'Studio move', 'Home renovation', 'Design workshop'];
    final provider = createProductionActionItemsProvider(send: (request) async {
      final path = Uri.parse(request.url).path;
      if (path == '/v1/action-items') {
        if (paged && (Uri.parse(request.url).queryParameters['offset'] ?? '0') != '0') {
          if (pageAttempts++ == 0) return f.response({}, 503);
          return f.response({
            'action_items': [
              {...f.task, 'id': 'next', 'description': 'Buy sunflowers'}
            ],
            'has_more': false
          });
        }
        return f.response({
          'action_items': [
            if (!empty)
              for (var i = 0; i < titles.length; i++)
                {
                  ...f.task,
                  'id': 'task-$i',
                  'description': titles[i],
                  'sort_order': (1 + i) * 1000,
                  'completed': i == titles.length - 1,
                  if (i == 4 || i == 8 || i == 10)
                    'workstream_id': 'p${i == 4 ? 0 : i == 8 ? 1 : 2}',
                  if (i == 0 || i == 3) 'due_at': DateTime.now().toUtc().toIso8601String(),
                }
          ],
          'has_more': paged
        });
      }
      if (path == '/v1/entities') {
        return f.response({
          'entities': [
            if (!empty)
              for (var i = 0; i < names.length; i++) {'entity_id': 'p$i', 'type': 'project', 'name': names[i]}
          ]
        });
      }
      if (path.startsWith('/v1/workstreams/')) {
        final id = path.split('/').last;
        return f.response({
          'workstream': {'workstream_id': id, 'title': names[int.parse(id.substring(1))], 'status': 'open'}
        });
      }
      return f.send(request);
    });
    addTearDown(provider.dispose);
    await provider.ensureLoaded();
    await pumpRenderApp(
        t,
        const Stack(children: [
          HomeRenderShell(tasks: ActionItemsPage(), requestInitialLoad: false),
          Positioned(
              left: 0,
              right: 0,
              bottom: 0,
              child: Material(type: MaterialType.transparency, child: TaskSelectionActionBar()))
        ]),
        brightness: light ? Brightness.light : Brightness.dark,
        providers: [
          ChangeNotifierProvider<ActionItemsProvider>.value(value: provider),
          ChangeNotifierProvider<HomeProvider>(create: (_) => HomeProvider()..setIndex(HomeProvider.tasksTab)),
          ChangeNotifierProvider<DeviceProvider>.value(value: AuditDeviceProvider()),
          ChangeNotifierProvider<CaptureProvider>.value(value: AuditCaptureProvider(AuditLive.idle)),
        ]);
    return provider;
  }

  Future<void> shot(WidgetTester t, String id) async {
    await settleRenderFrames(t);
    await captureRenderFrame(t, id, pixelRatio: 2);
  }

  Future<void> tap(WidgetTester t, String label) async {
    await t.tap(label == 'Projects' ? find.byKey(const ValueKey('tasks_projects_entry')) : find.text(label).last);
    await settleRenderFrames(t);
  }

  testWidgets('filtered tasks show continuation and retry until every page is searched', (t) async {
    await render(t, paged: true);
    await settleRenderFrames(t);
    await t.enterText(find.byType(EditableText).first, 'sunflowers');
    await settleRenderFrames(t);
    expect(find.byKey(const Key('tasks_no_matches_clear_search')), findsNothing);
    await t.tap(find.byKey(const Key('tasks_show_more')));
    await settleRenderFrames(t);
    final retry = find.byKey(const Key('tasks_load_more_failed'));
    expect(retry, findsOneWidget);
    await t.tap(find.descendant(of: retry, matching: find.byType(Text)).last);
    await settleRenderFrames(t);
    expect(find.text('Buy sunflowers'), findsOneWidget);
    expect(find.byKey(const Key('tasks_show_more')), findsNothing);
  });

  testWidgets('The search row covers the page background only while search pins it', (t) async {
    await render(t);
    Color row() => t
        .widget<ColoredBox>(find
            .ancestor(of: find.byKey(const ValueKey('tasks_search_field')), matching: find.byType(ColoredBox))
            .first)
        .color;
    expect(row().a, 0);
    await t.enterText(find.byType(EditableText).first, 'launch');
    await settleRenderFrames(t);
    expect(row().a, 1);
    await t.tap(find.byKey(const ValueKey('tasks_search_cancel')));
    await settleRenderFrames(t);
    expect(row().a, 0);
  });

  testWidgets('Task search with open and completed matches', (t) async {
    await render(t);
    await shot(t, '01-tasks');
    await t.enterText(find.byType(EditableText).first, 'launch');
    await shot(t, '02-search');
    expect(t.testTextInput.isVisible, isTrue);
    expect(find.byKey(const ValueKey('tasks_search_cancel')), findsOneWidget);
    expect(find.byKey(const ValueKey('tasks_add_button')), findsNothing);
    expect(find.byKey(const ValueKey('tasks_result_count')), findsOneWidget);
    expect(find.text('Completed'), findsWidgets);
    t.view.viewInsets = const FakeViewPadding(bottom: 305);
    await shot(t, '03-keyboard');
    await t.enterText(find.byType(EditableText).first, 'sunflowers');
    await shot(t, '04-none');
    t.view.resetViewInsets();
    await settleRenderFrames(t);
    await t.tap(find.byKey(const ValueKey('tasks_no_matches_clear_search')));
    await settleRenderFrames(t);
    expect(find.byKey(const ValueKey('tasks_add_button')), findsOneWidget);
    await t.enterText(find.byType(EditableText).first, 'room');
    await settleRenderFrames(t);
    await t.tap(find.byKey(const ValueKey('tasks_search_cancel')));
    await settleRenderFrames(t);
    expect(find.byKey(const ValueKey('tasks_add_button')), findsOneWidget);
    expect(find.text(titles[0]), findsOneWidget);
    expect(t.testTextInput.isVisible, isFalse);
  });
  testWidgets('Due menu, Show All and completed tasks', (t) async {
    final provider = await render(t);
    await t.tap(find.byKey(const ValueKey('tasks_due_filter')));
    await shot(t, '23-due-menu');
    await tap(t, 'Tomorrow');
    await shot(t, '24-empty-due');
    await t.tap(find.byKey(const ValueKey('tasks_no_matches_show_all')));
    await settleRenderFrames(t);
    await t.tap(find.byKey(const ValueKey('tasks_more_button')));
    await shot(t, '25-more');
    await tap(t, 'Show Completed');
    await shot(t, '26-completed');
    expect(provider.showCompletedView, isTrue);
    await t.tap(find.byKey(const ValueKey('tasks_completed_chip')));
    await settleRenderFrames(t);
    expect(provider.showCompletedView, isFalse);
    await provider.loadProjects();
    await shot(t, '27-labels');
    await t.tap(find.byKey(const ValueKey('tasks_more_button')));
    await settleRenderFrames(t);
    await tap(t, 'Group by Project');
    await shot(t, '28-grouped');
    expect(find.text('Spring launch'), findsOneWidget);
    expect(find.text('Studio move'), findsOneWidget);
  });
  testWidgets('Projects with a full task list', (t) async {
    await render(t);
    await tap(t, 'Projects');
    await shot(t, '05-projects');
    await tap(t, 'New Project');
    await shot(t, '06-new');
    expect(find.byKey(const ValueKey('project_name_field')), findsOneWidget);
    await t.enterText(find.byType(TextFormField).first, 'Spring workshop');
    await shot(t, '07-name');
    t.view.viewInsets = const FakeViewPadding(bottom: 305);
    await shot(t, '20-project-inset');
    t.view.resetViewInsets();
    await settleRenderFrames(t);
    await tap(t, 'Choose an existing task');
    await shot(t, '17-choose');
    await t.enterText(find.byType(EditableText).last, 'launch');
    await settleRenderFrames(t);
    await tap(t, titles[0]);
    await shot(t, '18-filtered');
    await tap(t, 'Use this task');
    await shot(t, '19-ready');
  });
  testWidgets('Manage project and rename', (t) async {
    await render(t);
    await tap(t, 'Projects');
    await t.tap(find.byKey(const ValueKey('project_menu_p0')));
    await settleRenderFrames(t);
    await shot(t, '08-actions');
    await tap(t, 'Rename Project');
    await shot(t, '09-rename');
  });
  testWidgets('First project', (t) async {
    await render(t, empty: true);
    await tap(t, 'Projects');
    await shot(t, '10-empty');
    await tap(t, 'New Project');
    await shot(t, '11-first');
  });
  testWidgets('Move several and pick from editor', (t) async {
    final p = await render(t);
    final ctx = t.element(find.byType(ActionItemsPage));
    p.startSelection();
    p.selectItem('task-0');
    p.selectItem('task-1');
    await shot(t, '12-selection');
    await t.tap(find.byIcon(Icons.drive_file_move_outline));
    await shot(t, '13-bulk');
    expect(find.byIcon(Icons.check_rounded), findsOneWidget);
    await t.binding.handlePopRoute();
    await settleRenderFrames(t);
    p.endSelection();
    showActionItemFormSheet(ctx, actionItem: p.actionItems.firstWhere((a) => a.id == 'task-0'));
    await shot(t, '14-edit');
    await tap(t, 'No project');
    await shot(t, '15-picker');
    await tap(t, 'New Project');
    await shot(t, '21-draft');
    await t.enterText(find.byKey(const ValueKey('project_name_field')), 'Studio move');
    await shot(t, '22-duplicate');
  });
  testWidgets('Light projects', (t) async {
    await render(t, light: true);
    await tap(t, 'Projects');
    await shot(t, '16-light');
  });
}
