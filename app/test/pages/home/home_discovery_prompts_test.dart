import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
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
    Widget Function(Widget)? wrap,
    VoidCallback? onAssign,
    Widget fallback = const Text('fallback'),
    ActionItemsProvider? tasks,
    HomeProvider? home,
    Future<HomeDiscoveryFlags?> Function()? readFlags,
    void Function(HomeDiscoveryPrompt prompt, String arm)? recordExposure,
  }) async {
    final slot = HomeDiscoveryPrompts(
      fallback: fallback,
      readFlags: readFlags ?? () async => (agent: true, mac: true, tasks: true),
      assignArm: (prompt, uid) {
        onAssign?.call();
        return arm;
      },
      recordExposure: recordExposure,
    );
    await withClock(
        Clock.fixed(_today),
        () => pumpRenderApp(
              tester,
              Scaffold(
                backgroundColor: OmiColors.surface0,
                body: SafeArea(child: wrap?.call(slot) ?? slot),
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

  for (final prompt in [HomeDiscoveryPrompt.mac, HomeDiscoveryPrompt.tasks]) {
    final label = prompt == HomeDiscoveryPrompt.mac ? 'Get Omi for Mac' : 'You have 6 unresolved tasks';
    for (final arm in ['control', 'test']) {
      for (final replaced in [false, true]) {
        _testHome('${prompt.name} $arm waits for the same visible slot, replaced before return: $replaced',
            (tester) async {
          await seed(elapsed: prompt == HomeDiscoveryPrompt.tasks ? 3 : 2);
          final tasks = _tasks();
          addTearDown(tasks.dispose);
          await tasks.ensureLoaded();
          final flags = Completer<HomeDiscoveryFlags?>();
          final scroll = ScrollController();
          final priority = ValueNotifier(false);
          addTearDown(scroll.dispose);
          addTearDown(priority.dispose);
          final decisions = <String>[];
          final exposures = <String>[];
          await mount(tester,
              arm: arm,
              tasks: tasks,
              readFlags: () => flags.future,
              onAssign: () => decisions.add(arm),
              recordExposure: (actual, value) {
                expect(actual, prompt);
                exposures.add(value);
              },
              wrap: (slot) => CustomScrollView(controller: scroll, slivers: [
                    SliverToBoxAdapter(
                        child: ValueListenableBuilder<bool>(
                      valueListenable: priority,
                      builder: (_, busy, child) => busy ? const Text('Voice') : child!,
                      child: slot,
                    )),
                    const SliverToBoxAdapter(child: SizedBox(height: 2400)),
                  ]));
          scroll.jumpTo(510);
          flags.complete((agent: true, mac: true, tasks: true));
          await tester.pumpAndSettle();
          expect(exposures, isEmpty);
          expect(decisions, isEmpty);
          expect(scroll.offset, 510);
          if (replaced) {
            priority.value = true;
            await tester.pumpAndSettle();
          }
          scroll.jumpTo(0);
          await tester.pumpAndSettle();
          expect(exposures, replaced ? isEmpty : equals([arm]));
          expect(decisions, replaced ? isEmpty : equals([arm]));
          expect(find.text(label), !replaced && arm == 'test' ? findsOneWidget : findsNothing);
          expect(
              find.text(replaced ? 'Voice' : 'fallback'), replaced || arm == 'control' ? findsOneWidget : findsNothing);
          expect(SharedPreferencesUtil().getInt('homeDiscovery/${prompt.name}/shownDay/$_uid'),
              !replaced && arm == 'test' ? homeDiscoveryLocalDay(_today) : 0);
          await tester.pumpWidget(const SizedBox.shrink());
        });
      }
    }

    for (final arm in ['control', 'test']) {
      _testHome('${prompt.name} $arm uses the same lower edge even with an empty fallback', (tester) async {
        await seed(elapsed: prompt == HomeDiscoveryPrompt.tasks ? 3 : 2);
        final tasks = _tasks();
        addTearDown(tasks.dispose);
        await tasks.ensureLoaded();
        final scroll = ScrollController();
        addTearDown(scroll.dispose);
        final exposures = <String>[];
        await mount(tester,
            arm: arm,
            tasks: tasks,
            fallback: const SizedBox.shrink(),
            recordExposure: (_, value) => exposures.add(value),
            wrap: (slot) => CustomScrollView(controller: scroll, slivers: [
                  SliverToBoxAdapter(child: SizedBox(height: defaultRenderViewport.height + 10)),
                  SliverToBoxAdapter(child: slot),
                  const SliverToBoxAdapter(child: SizedBox(height: 2400)),
                ]));
        expect(exposures, isEmpty);
        scroll.jumpTo(10);
        await tester.pumpAndSettle();
        expect(exposures, isEmpty);
        scroll.jumpTo(110);
        await tester.pumpAndSettle();
        expect(exposures, [arm]);
        if (arm == 'control') {
          expect(tester.getSize(find.byType(HomeDiscoveryPrompts, skipOffstage: false)).height, 0);
        }
        scroll.jumpTo(0);
        await tester.pumpAndSettle();
        scroll.jumpTo(110);
        await tester.pumpAndSettle();
        expect(exposures, [arm]);
        await tester.pumpWidget(const SizedBox.shrink());
      });
    }
  }

  _testHome('Mac off leaves its days quiet without shifting Tasks or Agent', (tester) async {
    final tasks = _tasks();
    addTearDown(tasks.dispose);
    await tasks.ensureLoaded();
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false));
    addTearDown(AgentCardGate.resetInstance);
    for (final elapsed in [2, 3, 4, 5]) {
      await seed(elapsed: elapsed, agentEligible: true);
      final exposures = <HomeDiscoveryPrompt>{};
      await mount(tester,
          tasks: tasks,
          readFlags: () async => (agent: true, mac: false, tasks: true),
          recordExposure: (prompt, arm) => exposures.add(prompt));
      expect(
          exposures,
          switch (elapsed) {
            3 => {HomeDiscoveryPrompt.tasks},
            4 => {HomeDiscoveryPrompt.agent},
            _ => <HomeDiscoveryPrompt>{},
          });
      expect(find.text('Get Omi for Mac'), findsNothing);
      expect(find.text('You have 6 unresolved tasks'), elapsed == 3 ? findsOneWidget : findsNothing);
      expect(find.byKey(const ValueKey('home_agent_card')), elapsed == 4 ? findsOneWidget : findsNothing);
      expect(SharedPreferencesUtil().getInt('homeDiscovery/firstDay/$_uid'), homeDiscoveryLocalDay(_today) - elapsed);
      await tester.pumpWidget(const SizedBox.shrink());
    }
  });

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

  for (final arm in ['control', 'test']) {
    _testHome('AI $arm survives disconnect, reconnect and a detached Home restart', (tester) async {
      await seed(elapsed: 1, agentEligible: true);
      AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false));
      addTearDown(AgentCardGate.resetInstance);
      final pendant = AuditDeviceProvider(connected: true, device: sampleRenderPendant);
      final detached = AuditDeviceProvider(device: BtDevice.empty());
      final paired = ValueNotifier(true);
      addTearDown(paired.dispose);
      addTearDown(pendant.dispose);
      addTearDown(detached.dispose);
      final exposures = <String>[];
      final card = find.byKey(const ValueKey('home_agent_card'));
      final expected = arm == 'control' ? findsNothing : findsOneWidget;
      Future<void> open() => mount(tester,
          arm: arm,
          readFlags: () async => (agent: true, mac: false, tasks: true),
          recordExposure: (prompt, value) => exposures.add(value),
          wrap: (slot) => ValueListenableBuilder<bool>(
              valueListenable: paired,
              builder: (_, connected, child) => ChangeNotifierProvider<DeviceProvider>.value(
                    value: connected ? pendant : detached,
                    child: child,
                  ),
              child: slot));
      await open();
      expect(exposures, contains(arm));
      expect(card, expected);
      exposures.clear();
      paired.value = false;
      await tester.pumpAndSettle();
      expect(card, expected);
      expect(exposures, isEmpty);
      await tester.pumpWidget(const SizedBox.shrink());
      await open();
      expect(card, expected);
      expect(exposures, isEmpty);
      paired.value = true;
      await tester.pumpAndSettle();
      expect(card, expected);
      expect(exposures, contains(arm));
      expect(
          SharedPreferencesUtil().getString(AgentCardGate.shownDayKey(_uid)), arm == 'control' ? isEmpty : isNotEmpty);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }

  _testHome('AI control waits for a confirmed off rule when unpaired, without affecting another account',
      (tester) async {
    await seed(elapsed: 1, agentEligible: true);
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false));
    addTearDown(AgentCardGate.resetInstance);
    final card = find.byKey(const ValueKey('home_agent_card'));
    await mount(tester, arm: 'control', recordExposure: (_, __) {});
    await tester.pumpWidget(const SizedBox.shrink());
    final read = Completer<HomeDiscoveryFlags?>();
    var reads = 0;
    Future<void> detached() => mount(tester,
        wrap: (slot) => ChangeNotifierProvider<DeviceProvider>(
            create: (_) => AuditDeviceProvider(device: BtDevice.empty()), child: slot),
        onAssign: () => fail('Disconnect must not assign an arm'),
        readFlags: () async => ++reads == 1 ? null : read.future);
    await detached();
    expect(card, findsNothing);
    await tester.pump(const Duration(seconds: 10));
    expect(card, findsNothing);
    read.complete((agent: false, mac: false, tasks: true));
    await tester.pumpAndSettle();
    expect(card, findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    SharedPreferencesUtil().uid = 'never-enrolled';
    await detached();
    expect(card, findsOneWidget);
    expect(reads, 2);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('a prior discovery day without an AI assignment keeps the ordinary unpaired card', (tester) async {
    await seed(elapsed: 1, agentEligible: true);
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false));
    addTearDown(AgentCardGate.resetInstance);
    await mount(tester,
        arm: 'control',
        wrap: (slot) => ChangeNotifierProvider<DeviceProvider>(
            create: (_) => AuditDeviceProvider(device: BtDevice.empty()), child: slot),
        readFlags: () => fail('No experiment read for an unpaired nonparticipant'),
        onAssign: () => fail('No assignment for an unpaired nonparticipant'));
    expect(find.byKey(const ValueKey('home_agent_card')), findsOneWidget);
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
