import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/pages/home/widgets/home_discovery_prompts.dart';
import 'package:omi/pages/settings/settings_drawer.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/experiments/home_discovery_prompt_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/share_omi_for_mac.dart';

import '../../../integration_test/visual_audit/fakes.dart';
import '../../helpers/render_shells.dart';

const _shareChannel = MethodChannel('dev.fluttercommunity.plus/share');
const _uid = 'owner';
const _dismiss = ValueKey('home-setup-dismiss');
final _today = DateTime(2026, 12, 12, 10);

// Home picks its card from the local day, and the widget rebuilds after mount (late flags,
// refresh timers), so the whole test runs on [_today]; the real clock would pick the card.
void _testHome(String description, WidgetTesterCallback body) =>
    testWidgets(description, (tester) => withClock(Clock.fixed(_today), () => body(tester)));

ActionItemsProvider _tasks({bool partial = false}) => ActionItemsProvider(getActionItems: ({
      int limit = 100,
      int offset = 0,
      bool? completed,
      String? conversationId,
      DateTime? startDate,
      DateTime? endDate,
      DateTime? dueStartDate,
      DateTime? dueEndDate,
    }) async {
      return ActionItemsResponse(
        actionItems: List.generate(
          7,
          (index) => ActionItemWithMetadata(id: '$index', description: 'Task $index', completed: index == 6),
        ),
        hasMore: partial,
      );
    });

void main() {
  setUpAll(loadFonts);

  test('fixed day slots have no first-day prompt and repeat every three local days', () {
    final start = DateTime(2026, 12, 10);
    final first = homeDiscoveryLocalDay(start);
    expect(List.generate(7, (index) => homeDiscoveryPrompt(DateTime(2026, 12, 10 + index, 23), first)), [
      null,
      HomeDiscoveryPrompt.agent,
      HomeDiscoveryPrompt.mac,
      HomeDiscoveryPrompt.tasks,
      HomeDiscoveryPrompt.agent,
      HomeDiscoveryPrompt.mac,
      HomeDiscoveryPrompt.tasks,
    ]);
  });

  test('tasks need five open items and reappear after exactly 14 days', () {
    expect(homeTasksPromptDue(4, _today, 0), isFalse);
    expect(homeTasksPromptDue(5, _today, 0), isTrue);
    final threshold = _today.subtract(const Duration(days: 14)).millisecondsSinceEpoch;
    expect(homeTasksPromptDue(5, _today, threshold + 1), isFalse);
    expect(homeTasksPromptDue(5, _today, threshold), isTrue);
  });

  Future<void> seed({int elapsed = 0, bool agentEligible = false}) async {
    SharedPreferences.setMockInitialValues({
      'uid': _uid,
      'homeDiscovery/firstDay/$_uid': homeDiscoveryLocalDay(_today) - elapsed,
      'agentCard/v1/dismissed/$_uid': !agentEligible,
    });
    await SharedPreferencesUtil.init();
  }

  Future<void> mount(
    WidgetTester tester, {
    String arm = 'test',
    ActionItemsProvider? tasks,
    HomeProvider? home,
    Future<HomeDiscoveryFlags?> Function()? readFlags,
    void Function(HomeDiscoveryPrompt prompt, String arm)? recordExposure,
  }) async {
    await withClock(
        Clock.fixed(_today),
        () => pumpRenderApp(
              tester,
              Scaffold(
                backgroundColor: OmiColors.surface0,
                body: SafeArea(
                    child: HomeDiscoveryPrompts(
                  fallback: const Text('fallback'),
                  readFlags: readFlags ?? () async => (agent: true, mac: true, tasks: true),
                  assignArm: (prompt, uid) => arm,
                  recordExposure: recordExposure,
                )),
              ),
              brightness: Brightness.light,
              providers: [
                ChangeNotifierProvider<ConversationProvider>(create: (_) => seededHomeConversationProvider()),
                ChangeNotifierProvider<DeviceProvider>(
                  create: (_) => AuditDeviceProvider(connected: true, battery: 82, device: sampleRenderPendant),
                ),
                if (tasks != null) ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks),
                if (home != null) ChangeNotifierProvider<HomeProvider>.value(value: home),
              ],
            ));
  }

  _testHome('Mac treatment opens the share sheet and then retires the row', (tester) async {
    await seed(elapsed: 2);
    MethodCall? share;
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(_shareChannel, (call) async {
      share = call;
      return 'dev.fluttercommunity.plus/share/success';
    });
    addTearDown(() => messenger.setMockMethodCallHandler(_shareChannel, null));
    await mount(tester);
    await tester.tap(find.text('Get Omi for Mac'));
    await tester.pumpAndSettle();
    expect(share?.arguments, containsPair('text', omiForMacDownloadUrl));
    expect(find.text('Get Omi for Mac'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('dismissal retires Mac and the control arm never shows it', (tester) async {
    await seed(elapsed: 2);
    await mount(tester, arm: 'control');
    expect(find.text('Get Omi for Mac'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    await mount(tester);
    await tester.tap(find.byKey(_dismiss));
    await tester.pumpAndSettle();
    expect(find.text('Get Omi for Mac'), findsNothing);
    expect(SharedPreferencesUtil().getBool('homeDiscovery/macRetired/$_uid'), isTrue);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('Tasks shows the complete count and opens the existing tab', (tester) async {
    await seed(elapsed: 3);
    final tasks = _tasks();
    final home = HomeProvider();
    addTearDown(tasks.dispose);
    addTearDown(home.dispose);
    await tasks.ensureLoaded();
    await mount(tester, tasks: tasks, home: home);
    await tester.tap(find.text('You have 6 unresolved tasks'));
    await tester.pumpAndSettle();
    expect(home.selectedIndex, HomeProvider.tasksTab);
    expect(find.text('You have 6 unresolved tasks'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('Tasks stays hidden for a partial page', (tester) async {
    await seed(elapsed: 3);
    final tasks = _tasks(partial: true);
    addTearDown(tasks.dispose);
    await tasks.ensureLoaded();
    await mount(tester, tasks: tasks);
    expect(find.text('You have 6 unresolved tasks'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('late flags do not leak the AI card to control, and a fresh off rule restores it', (tester) async {
    await seed(elapsed: 1, agentEligible: true);
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false));
    addTearDown(AgentCardGate.resetInstance);
    final firstRead = Completer<HomeDiscoveryFlags?>();
    final pendingRefresh = Completer<HomeDiscoveryFlags?>();
    var reads = 0;
    final arms = <String>[];
    await mount(tester,
        arm: 'control',
        readFlags: () {
          reads++;
          return switch (reads) {
            1 => firstRead.future,
            2 => Future.value((agent: false, mac: true, tasks: true)),
            _ => pendingRefresh.future,
          };
        },
        recordExposure: (prompt, arm) => arms.add(arm));
    final agent = find.byKey(const ValueKey('home_agent_card'));
    expect(agent, findsNothing);
    firstRead.complete((agent: true, mac: true, tasks: true));
    await tester.pumpAndSettle();
    expect(agent, findsNothing);
    expect(arms, contains('control'));
    await tester.pump(const Duration(minutes: 2));
    await tester.pumpAndSettle();
    expect(agent, findsOneWidget);
    await tester.pump(const Duration(minutes: 2));
    await tester.pumpAndSettle();
    expect(agent, findsNothing);
    pendingRefresh.complete((agent: true, mac: true, tasks: true));
    await tester.pumpAndSettle();
    expect(agent, findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('an eligible tasks control has no exposure until Home is selected', (tester) async {
    await seed(elapsed: 3);
    final tasks = _tasks();
    final home = HomeProvider()..setIndex(HomeProvider.tasksTab);
    addTearDown(tasks.dispose);
    addTearDown(home.dispose);
    await tasks.ensureLoaded();
    final exposures = <HomeDiscoveryPrompt>[];
    await mount(tester,
        arm: 'control', tasks: tasks, home: home, recordExposure: (prompt, arm) => exposures.add(prompt));
    expect(exposures, isEmpty);
    await withClock(Clock.fixed(_today), () async {
      home.setIndex(HomeProvider.homeTab);
      await tester.pumpAndSettle();
    });
    expect(exposures, contains(HomeDiscoveryPrompt.tasks));
    expect(find.text('You have 6 unresolved tasks'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  if (const String.fromEnvironment('OMI_RENDER_OUTPUT').isNotEmpty) {
    _testHome('render Mac prompt in Home', (tester) async {
      await seed(elapsed: 2);
      await withClock(Clock.fixed(_today), () => pumpHomeShell(tester, brightness: Brightness.light));
      expect(find.text('Get Omi for Mac'), findsOneWidget);
      await captureRenderFrame(tester, '001-mobile-ios-home-mac-prompt');
      await tester.pumpWidget(const SizedBox.shrink());
    });

    _testHome('render tasks prompt in Home', (tester) async {
      await seed(elapsed: 3);
      final tasks = _tasks();
      addTearDown(tasks.dispose);
      await tasks.ensureLoaded();
      await withClock(
          Clock.fixed(_today),
          () => pumpHomeShell(tester,
              brightness: Brightness.light,
              providers: [ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks)]));
      expect(find.text('You have 6 unresolved tasks'), findsOneWidget);
      await captureRenderFrame(tester, '002-mobile-ios-home-unresolved-tasks');
      await tester.pumpWidget(const SizedBox.shrink());
    });

    _testHome('render Mac row in Settings', (tester) async {
      await seed();
      await pumpRenderApp(
        tester,
        const Scaffold(body: SafeArea(child: SettingsDrawer())),
        brightness: Brightness.light,
      );
      await tester.scrollUntilVisible(find.text('Get Omi for Mac'), 200);
      await tester.pumpAndSettle();
      await captureRenderFrame(tester, '003-mobile-ios-settings-mac-row');
    });
  }
}
