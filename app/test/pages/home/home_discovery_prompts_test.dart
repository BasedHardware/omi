import 'dart:async';
import 'dart:convert';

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

ActionItemsProvider _tasks({bool partial = false}) => ActionItemsProvider(
      getActionItems: ({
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
      },
    );

void main() {
  setUpAll(loadFonts);

  test('fixed day slots have no first-day prompt and repeat every three local days', () {
    final start = DateTime(2026, 12, 10);
    final first = homeDiscoveryLocalDay(start);
    expect(List.generate(7, (index) => homeDiscoveryPrompts(DateTime(2026, 12, 10 + index, 23), first)), [
      <HomeDiscoveryPrompt>[],
      [HomeDiscoveryPrompt.agent],
      [HomeDiscoveryPrompt.mac],
      [HomeDiscoveryPrompt.tasks],
      [HomeDiscoveryPrompt.agent],
      [HomeDiscoveryPrompt.mac],
      [HomeDiscoveryPrompt.tasks],
    ]);
  });

  test('a rule payload moves its card to other days and leaves the others where they were', () {
    final first = homeDiscoveryLocalDay(DateTime(2026, 12, 10));
    List<List<HomeDiscoveryPrompt>> week(HomeDiscoveryFlags flags) =>
        List.generate(6, (index) => homeDiscoveryPrompts(DateTime(2026, 12, 10 + index), first, flags));
    const a = HomeDiscoveryPrompt.agent, m = HomeDiscoveryPrompt.mac, t = HomeDiscoveryPrompt.tasks;
    HomeDiscoveryFlags tasks(Object payload) =>
        HomeDiscoveryFlags(agent: true, mac: true, tasks: true, tasksTuning: HomeCardTuning.parse(payload));
    expect(week(tasks({'first_day': 1, 'every_days': 2})), [
      [t],
      [a],
      [m, t],
      <HomeDiscoveryPrompt>[],
      [a, t],
      [m],
    ]);
    // show_days wins over first_day and every_days.
    expect(week(tasks('{"show_days": [2, 6], "first_day": 1, "every_days": 1}')), [
      <HomeDiscoveryPrompt>[],
      [a, t],
      [m],
      <HomeDiscoveryPrompt>[],
      [a],
      [m, t],
    ]);
  });

  test('a payload with one bad field is refused whole and reported once', () {
    for (final bad in <Object>[
      'not json',
      [1],
      {'percent': 101},
      {'percent': '50'},
      {'first_day': 0},
      {'every_days': 2.5},
      {'show_days': <int>[]},
      {
        'show_days': [1, 'two']
      },
      {'max_shows': 0},
      {'min_open_tasks': -1},
      {'text': 'Get Omi for Mac'},
      {
        'text': {'title': ''}
      },
      {
        'text': {
          'title': {'en': 5}
        }
      },
    ]) {
      expect(() => HomeCardTuning.parse(bad), throwsFormatException, reason: '$bad');
    }
    var reported = 0;
    final payload = {'percent': 30, 'first_day': 'tomorrow'};
    for (var read = 0; read < 3; read++) {
      final tuning = HomeDiscoveryPromptGate.tuning('test-bad-payload', payload, onMalformed: () => reported++);
      expect((tuning.percent, tuning.firstDay), (100, null));
    }
    expect(reported, 1);
    expect(HomeDiscoveryPromptGate.tuning('test-no-payload', null, onMalformed: () => reported++).percent, 100);
    expect(reported, 1);
    // Fields this build does not know are ignored, so a newer payload still applies here.
    expect(HomeCardTuning.parse({'percent': 40, 'later_field': true}).percent, 40);
  });

  test('percent keeps the same accounts in as it grows, per rule', () {
    final uids = List.generate(2000, (index) => 'sample-uid-$index');
    Set<String> held(String key, int percent) => {
          for (final uid in uids)
            if (HomeCardTuning(percent: percent).includes(key, uid)) uid
        };
    expect(held('mobile-home-mac-card', 0), isEmpty);
    expect(held('mobile-home-mac-card', 100), hasLength(2000));
    final twenty = held('mobile-home-mac-card', 20);
    final fifty = held('mobile-home-mac-card', 50);
    expect(twenty.length, inInclusiveRange(340, 460));
    expect(fifty.length, inInclusiveRange(920, 1080));
    expect(fifty.containsAll(twenty), isTrue);
    expect(held('mobile-home-tasks-card', 20), isNot(twenty));
  });

  test('text is one line for every language or a map by locale, else the app\'s own', () {
    final tuning = HomeCardTuning.parse({
      'text': {
        'title': {'pt_BR': 'Baixe o Omi', 'es': 'Omi para Mac'},
        'subtitle': 'Free',
      },
    });
    expect(tuning.titleFor('pt_BR'), 'Baixe o Omi');
    expect(tuning.titleFor('es_MX'), 'Omi para Mac');
    expect(tuning.titleFor('en'), isNull);
    expect(tuning.subtitleFor('ja'), 'Free');
  });

  test('tasks need five open items and reappear after exactly 14 days', () {
    expect(homeTasksPromptDue(3, _today, 0, minOpen: 3), isTrue);
    expect(homeTasksPromptDue(4, _today, 0), isFalse);
    expect(homeTasksPromptDue(5, _today, 0), isTrue);
    final threshold = _today.subtract(const Duration(days: 14)).millisecondsSinceEpoch;
    expect(homeTasksPromptDue(5, _today, threshold + 1), isFalse);
    expect(homeTasksPromptDue(5, _today, threshold), isTrue);
  });

  Future<void> seed({int elapsed = 0, bool agentEligible = false}) async {
    SharedPreferences.setMockInitialValues({
      'uid': _uid,
      'btDevice': jsonEncode(sampleRenderPendant.toJson()),
      'homeDiscovery/firstDay/$_uid': homeDiscoveryLocalDay(_today) - elapsed,
      'agentCard/v1/dismissed/$_uid': !agentEligible,
    });
    await SharedPreferencesUtil.init();
  }

  Future<void> mount(
    WidgetTester tester, {
    Widget Function(Widget)? wrap,
    Widget fallback = const Text('fallback'),
    ActionItemsProvider? tasks,
    HomeProvider? home,
    Future<HomeDiscoveryFlags?> Function()? readFlags,
    void Function(String key, String arm)? recordExposure,
    Future<void> Function(Uri link)? openLink,
  }) async {
    final slot = HomeDiscoveryPrompts(
      fallback: fallback,
      recordExposure: recordExposure,
      openLink: openLink,
      readFlags: readFlags ?? () async => const HomeDiscoveryFlags(agent: true, mac: true, tasks: true),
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
      ),
    );
  }

  // Every account gets the card: no arm is drawn, so the uid cannot decide it.
  for (final prompt in [HomeDiscoveryPrompt.mac, HomeDiscoveryPrompt.tasks]) {
    final label = prompt == HomeDiscoveryPrompt.mac ? 'Get Omi for Mac' : 'You have 6 unresolved tasks';
    for (final replaced in [false, true]) {
      _testHome('${prompt.name} counts Shown once the slot is on screen, replaced before return: $replaced', (
        tester,
      ) async {
        await seed(elapsed: prompt == HomeDiscoveryPrompt.tasks ? 3 : 2);
        final tasks = _tasks();
        addTearDown(tasks.dispose);
        await tasks.ensureLoaded();
        final flags = Completer<HomeDiscoveryFlags?>();
        final scroll = ScrollController();
        final priority = ValueNotifier(false);
        addTearDown(scroll.dispose);
        addTearDown(priority.dispose);
        int shownDay() => SharedPreferencesUtil().getInt('homeDiscovery/${prompt.name}/shownDay/$_uid');
        await mount(
          tester,
          tasks: tasks,
          readFlags: () => flags.future,
          wrap: (slot) => CustomScrollView(
            controller: scroll,
            slivers: [
              SliverToBoxAdapter(
                child: ValueListenableBuilder<bool>(
                  valueListenable: priority,
                  builder: (_, busy, child) => busy ? const Text('Voice') : child!,
                  child: slot,
                ),
              ),
              const SliverToBoxAdapter(child: SizedBox(height: 2400)),
            ],
          ),
        );
        scroll.jumpTo(510);
        flags.complete(const HomeDiscoveryFlags(agent: true, mac: true, tasks: true));
        await tester.pumpAndSettle();
        expect(shownDay(), 0);
        expect(scroll.offset, 510);
        if (replaced) {
          priority.value = true;
          await tester.pumpAndSettle();
        }
        scroll.jumpTo(0);
        await tester.pumpAndSettle();
        expect(find.text(label), replaced ? findsNothing : findsOneWidget);
        expect(find.text(replaced ? 'Voice' : 'fallback'), replaced ? findsOneWidget : findsNothing);
        expect(shownDay(), replaced ? 0 : homeDiscoveryLocalDay(_today));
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
      await mount(tester,
          tasks: tasks, readFlags: () async => const HomeDiscoveryFlags(agent: true, mac: false, tasks: true));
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

  _testHome('dismissal retires Mac', (tester) async {
    await seed(elapsed: 2);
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

  _testHome('AI shows on its day and stays through disconnect, reconnect and a detached Home restart', (tester) async {
    await seed(elapsed: 1, agentEligible: true);
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false));
    addTearDown(AgentCardGate.resetInstance);
    final pendant = AuditDeviceProvider(connected: true, device: sampleRenderPendant);
    final detached = AuditDeviceProvider(device: BtDevice.empty());
    final paired = ValueNotifier(true);
    addTearDown(paired.dispose);
    addTearDown(pendant.dispose);
    addTearDown(detached.dispose);
    final card = find.byKey(const ValueKey('home_agent_card'));
    Future<void> open() => mount(
          tester,
          readFlags: () async => const HomeDiscoveryFlags(agent: true, mac: false, tasks: true),
          wrap: (slot) => ValueListenableBuilder<bool>(
            valueListenable: paired,
            builder: (_, connected, child) =>
                ChangeNotifierProvider<DeviceProvider>.value(value: connected ? pendant : detached, child: child),
            child: slot,
          ),
        );
    await open();
    expect(card, findsOneWidget);
    paired.value = false;
    await tester.pumpAndSettle();
    expect(card, findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    await open();
    expect(card, findsOneWidget);
    paired.value = true;
    await tester.pumpAndSettle();
    expect(card, findsOneWidget);
    expect(SharedPreferencesUtil().getString(AgentCardGate.shownDayKey(_uid)), isNotEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('an account an earlier build held in AI control gets the card, paired or not', (tester) async {
    await seed(elapsed: 1, agentEligible: true);
    await SharedPreferencesUtil().saveBool('homeDiscovery/agentControl/v1/$_uid', true);
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false));
    addTearDown(AgentCardGate.resetInstance);
    final card = find.byKey(const ValueKey('home_agent_card'));
    await mount(tester);
    expect(card, findsOneWidget);
    expect(find.text('Press your Omi, ask ChatGPT'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    await SharedPreferencesUtil().btDeviceForget(sampleRenderPendant.id);
    await mount(
      tester,
      wrap: (slot) => ChangeNotifierProvider<DeviceProvider>(
        create: (_) => AuditDeviceProvider(device: BtDevice.empty()),
        child: slot,
      ),
      readFlags: () => fail('No rule read without a pendant'),
    );
    expect(card, findsOneWidget);
    expect(find.text('Connect Omi to your AI agents'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    await SharedPreferencesUtil().btDeviceSet(sampleRenderPendant);
    await SharedPreferencesUtil().saveStringList('pairedDeviceIds:last-owner', [sampleRenderPendant.id]);
    await mount(tester, readFlags: () => fail('No rule read for a pendant only another account connected'));
    expect(card, findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('the press is offered only where one press asks', (tester) async {
    Future<void> expectPress(bool shown) async {
      await mount(tester);
      expect(find.text('Press your Omi, ask ChatGPT'), shown ? findsOneWidget : findsNothing);
      expect(find.text('Connect Omi to your AI agents'), shown ? findsNothing : findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
    }

    await seed(elapsed: 1, agentEligible: true);
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false));
    addTearDown(AgentCardGate.resetInstance);
    final prefs = SharedPreferencesUtil();
    await expectPress(true);
    await prefs.saveBool('omiButtonActionsEnabled', false);
    await expectPress(false);
    await prefs.saveBool('omiButtonActionsEnabled', true);
    await prefs.saveDoubleTapAction(3);
    await expectPress(false);
    await prefs.saveDoubleTapAction(0);
    await prefs.btDeviceSet(sampleRenderPendant.copyWith(modelNumber: 'Omi DevKit 2'));
    await expectPress(false);
  });

  _testHome('the rules are kill switches: unread shows the fallback, off restores the previous Home', (tester) async {
    await seed(elapsed: 2, agentEligible: true);
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false));
    addTearDown(AgentCardGate.resetInstance);
    final firstRead = Completer<HomeDiscoveryFlags?>();
    var reads = 0;
    await mount(
      tester,
      readFlags: () => switch (++reads) {
        1 => firstRead.future,
        2 => Future.value(const HomeDiscoveryFlags(agent: false, mac: false, tasks: false)),
        _ => Future.value(const HomeDiscoveryFlags(agent: true, mac: true, tasks: true)),
      },
    );
    final agent = find.byKey(const ValueKey('home_agent_card'));
    final mac = find.text('Get Omi for Mac');
    expect(find.text('fallback'), findsOneWidget);
    firstRead.complete(null);
    await tester.pumpAndSettle();
    expect(find.text('fallback'), findsOneWidget);
    expect(agent, findsNothing);
    expect(mac, findsNothing);
    await tester.pump(const Duration(seconds: 10));
    await tester.pumpAndSettle();
    expect(agent, findsOneWidget);
    expect(mac, findsNothing);
    await tester.pump(const Duration(minutes: 2));
    await tester.pumpAndSettle();
    expect(agent, findsNothing);
    expect(mac, findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('the tasks card waits until Home is selected', (tester) async {
    await seed(elapsed: 3);
    final tasks = _tasks();
    final home = HomeProvider()..setIndex(HomeProvider.tasksTab);
    addTearDown(tasks.dispose);
    addTearDown(home.dispose);
    await tasks.ensureLoaded();
    await mount(tester, tasks: tasks, home: home);
    expect(find.text('You have 6 unresolved tasks'), findsNothing);
    expect(SharedPreferencesUtil().getInt('homeDiscovery/tasks/shownDay/$_uid'), 0);
    await withClock(Clock.fixed(_today), () async {
      home.setIndex(HomeProvider.homeTab);
      await tester.pumpAndSettle();
    });
    expect(find.text('You have 6 unresolved tasks'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  HomeDiscoveryFlags tuned({Object? agent, Object? mac, Object? tasks, Object? cards, bool builtIn = true}) =>
      HomeDiscoveryFlags(
        agent: builtIn,
        mac: builtIn,
        tasks: builtIn,
        agentTuning: HomeCardTuning.parse(agent),
        macTuning: HomeCardTuning.parse(mac),
        tasksTuning: HomeCardTuning.parse(tasks),
        remote: HomeDiscoveryPromptGate.remoteCards(cards, onMalformed: () {}),
      );

  test('the card list keeps its good entries and reports each bad one once', () {
    var reported = 0;
    List<HomeRemoteCard> read(Object? payload) =>
        HomeDiscoveryPromptGate.remoteCards(payload, onMalformed: () => reported++);
    expect(read(null), isEmpty);
    expect(reported, 0);
    expect(read('not json'), isEmpty);
    expect(read({'cards': 'none'}), isEmpty);
    expect(reported, 2);
    Map<String, Object> card(int id, [Map<String, Object> more = const {}]) => {
          'id': id,
          'text': {'title': 'Card $id'},
          'action': 'tasks',
          ...more,
        };
    final cards = read({
      'cards': [
        card(1, {'action': 'https://www.omi.me/pages/black-friday', 'start': '2026-12-10', 'end': '2026-12-12'}),
        card(2, {'action': 'connect_agent', 'percent': 25, 'max_shows': 2}),
        card(2),
        card(3, {'action': 'https://omi.me.evil.example/x'}),
        card(4, {'action': 'http://omi.me/plain'}),
        card(5, {'action': 'settings'}),
        card(6, {'start': 'tomorrow'}),
        card(7, {'percent': 500}),
        {'id': 8, 'action': 'tasks'},
        {
          'id': 'nine',
          'text': {'title': 'Card nine'},
          'action': 'tasks'
        },
      ],
    });
    expect(cards.map((c) => (c.id, c.action)), [
      (1, HomeRemoteCardAction.url),
      (2, HomeRemoteCardAction.connectAgent),
    ]);
    expect(reported, 10);
    expect(cards.first.link, Uri.parse('https://www.omi.me/pages/black-friday'));
    expect(cards.first.liveOn(DateTime(2026, 12, 9, 23, 59)), isFalse);
    expect(cards.first.liveOn(DateTime(2026, 12, 10)), isTrue);
    expect(cards.first.liveOn(DateTime(2026, 12, 12, 23, 59)), isTrue);
    expect(cards.first.liveOn(DateTime(2026, 12, 13)), isFalse);
    expect((cards.last.tuning.percent, cards.last.tuning.maxShows), (25, 2));
    expect(cards.last.exposureKey, 'mobile-home-cards.2');
  });

  _testHome('a server-defined card takes a day no built-in card uses and opens its link once', (tester) async {
    await seed(elapsed: 0);
    final opened = <Uri>[];
    final flags = tuned(
      cards: {
        'cards': [
          {
            'id': 4,
            'text': {
              'title': {'en': 'See what is new in Omi'},
              'subtitle': 'Two minutes',
            },
            'action': 'https://www.omi.me/pages/new',
          },
        ],
      },
    );
    await mount(tester, readFlags: () async => flags, openLink: (link) async => opened.add(link));
    expect(find.text('See what is new in Omi'), findsOneWidget);
    expect(find.text('Two minutes'), findsOneWidget);
    expect(SharedPreferencesUtil().getInt('homeDiscovery/remote/4/shows/$_uid'), 1);
    await tester.tap(find.text('See what is new in Omi'));
    await tester.pumpAndSettle();
    expect(opened, [Uri.parse('https://www.omi.me/pages/new')]);
    expect(find.text('See what is new in Omi'), findsNothing);
    expect(find.text('fallback'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());

    // On the Mac card's day the built-in card comes first.
    await seed(elapsed: 2);
    await mount(tester, readFlags: () async => flags);
    expect(find.text('Get Omi for Mac'), findsOneWidget);
    expect(find.text('See what is new in Omi'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('server-defined cards keep their dates, order, quiet days and share, with the three rules off', (
    tester,
  ) async {
    await seed(elapsed: 0);
    final prefs = SharedPreferencesUtil();
    final exposures = <(String, String)>[];
    Map<String, Object> card(int id, [Map<String, Object> more = const {}]) => {
          'id': id,
          'text': {'title': 'Card $id'},
          'action': 'tasks',
          ...more,
        };
    final flags = tuned(
      builtIn: false,
      cards: {
        'cards': [
          card(1, {'end': '2026-12-11'}),
          card(2, {'start': '2026-12-13'}),
          card(3, {'quiet_days_after_dismiss': 5}),
          card(4, {'percent': 0}),
          card(5),
        ],
      },
    );
    Future<void> open() => mount(
          tester,
          readFlags: () async => flags,
          recordExposure: (key, arm) => exposures.add((key, arm)),
        );
    await open();
    expect(find.text('Card 3'), findsOneWidget);
    await tester.tap(find.byKey(_dismiss));
    await tester.pumpAndSettle();
    expect(find.text('Card 3'), findsNothing);
    // Card 4 holds everyone out, so today's slot is spent on its control side.
    expect(find.text('fallback'), findsOneWidget);
    expect(exposures, [('mobile-home-cards.4', 'control')]);
    await tester.pumpWidget(const SizedBox.shrink());

    await prefs.saveInt(
      'homeDiscovery/remote/3/answeredAt/$_uid',
      _today.subtract(const Duration(days: 5)).millisecondsSinceEpoch,
    );
    await open();
    expect(find.text('Card 3'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('a rule payload sets the Mac card text, and a dismissal ends after its quiet days', (tester) async {
    await seed(elapsed: 2);
    final prefs = SharedPreferencesUtil();
    final flags = tuned(
      mac: {
        'text': {'title': 'Omi on your Mac', 'subtitle': 'Free download'},
        'quiet_days_after_dismiss': 7,
      },
    );
    await mount(tester, readFlags: () async => flags);
    expect(find.text('Omi on your Mac'), findsOneWidget);
    expect(find.text('Free download'), findsOneWidget);
    await tester.tap(find.byKey(_dismiss));
    await tester.pumpAndSettle();
    expect(find.text('Omi on your Mac'), findsNothing);
    expect(prefs.getInt('homeDiscovery/macDismissedAt/$_uid'), _today.millisecondsSinceEpoch);
    await tester.pumpWidget(const SizedBox.shrink());

    final sixDays = _today.subtract(const Duration(days: 6)).millisecondsSinceEpoch;
    await prefs.saveInt('homeDiscovery/macDismissedAt/$_uid', sixDays);
    await mount(tester, readFlags: () async => flags);
    expect(find.text('Omi on your Mac'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());

    await prefs.saveInt('homeDiscovery/macDismissedAt/$_uid', sixDays - Duration.millisecondsPerDay);
    await mount(tester, readFlags: () async => flags);
    expect(find.text('Omi on your Mac'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());

    // Without quiet days in the payload a dismissal stays final, as before.
    await mount(tester);
    expect(find.text('Get Omi for Mac'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('max_shows stops a card after that many days on screen', (tester) async {
    await seed(elapsed: 2);
    final prefs = SharedPreferencesUtil();
    final flags = tuned(mac: {'max_shows': 2});
    await mount(tester, readFlags: () async => flags);
    expect(find.text('Get Omi for Mac'), findsOneWidget);
    expect(prefs.getInt('homeDiscovery/mac/shows/$_uid'), 1);
    await tester.pumpWidget(const SizedBox.shrink());

    // Still today: the second look is the same show.
    await mount(tester, readFlags: () async => flags);
    expect(prefs.getInt('homeDiscovery/mac/shows/$_uid'), 1);
    await tester.pumpWidget(const SizedBox.shrink());

    await prefs.saveInt('homeDiscovery/mac/shows/$_uid', 2);
    await mount(tester, readFlags: () async => flags);
    expect(find.text('Get Omi for Mac'), findsOneWidget, reason: 'the day it reached the limit stays');
    await tester.pumpWidget(const SizedBox.shrink());

    await prefs.saveInt('homeDiscovery/mac/shownDay/$_uid', homeDiscoveryLocalDay(_today) - 3);
    await mount(tester, readFlags: () async => flags);
    expect(find.text('Get Omi for Mac'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('the tasks payload sets the open-task floor, the text and its own day', (tester) async {
    final tasks = _tasks();
    addTearDown(tasks.dispose);
    await tasks.ensureLoaded();
    await seed(elapsed: 3);
    await mount(tester, tasks: tasks, readFlags: () async => tuned(tasks: {'min_open_tasks': 7}));
    expect(find.byKey(const ValueKey('home_tasks_card')), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());

    // Day 3 is the Mac card's; the tasks rule claims it too and takes it when Mac has nothing to show.
    await seed(elapsed: 2);
    await SharedPreferencesUtil().saveBool('homeDiscovery/macRetired/$_uid', true);
    final flags = tuned(
      tasks: {
        'show_days': [3],
        'min_open_tasks': 6,
        'text': {
          'title': {'en': 'Close {count} open tasks'}
        },
      },
    );
    await mount(tester, tasks: tasks, readFlags: () async => flags);
    expect(find.text('Close 6 open tasks'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  _testHome('the agent payload sets its text, and a dismissal ends after its quiet days', (tester) async {
    await seed(elapsed: 1);
    final prefs = SharedPreferencesUtil();
    await prefs.saveInt(
      AgentCardGate.dismissedAtKey(_uid),
      _today.subtract(const Duration(days: 3)).millisecondsSinceEpoch,
    );
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => false, now: () => _today));
    addTearDown(AgentCardGate.resetInstance);
    final card = find.byKey(const ValueKey('home_agent_card'));
    await mount(tester, readFlags: () async => tuned(agent: {'quiet_days_after_dismiss': 4}));
    expect(card, findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());

    await mount(
      tester,
      readFlags: () async => tuned(
        agent: {
          'quiet_days_after_dismiss': 3,
          'text': {'title': 'Ask Claude about your day'},
        },
      ),
    );
    expect(card, findsOneWidget);
    expect(find.text('Ask Claude about your day'), findsOneWidget);
    expect(prefs.getInt('homeDiscovery/agent/shows/$_uid'), 1);
    await tester.pumpWidget(const SizedBox.shrink());

    // A dismissal made before this build has no time on record and stays final.
    await prefs.remove(AgentCardGate.dismissedAtKey(_uid));
    await mount(tester, readFlags: () async => tuned(agent: {'quiet_days_after_dismiss': 0}));
    expect(card, findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  for (final percent in [0, 50, 99]) {
    _testHome('a rule at $percent percent holds accounts out and counts both sides once on screen', (tester) async {
      await seed(elapsed: 2);
      final exposures = <(String, String)>[];
      final inTest = HomeCardTuning(percent: percent).includes('mobile-home-mac-card', _uid);
      await mount(
        tester,
        readFlags: () async => tuned(mac: {'percent': percent}),
        recordExposure: (key, arm) => exposures.add((key, arm)),
      );
      await tester.pumpAndSettle();
      expect(find.text('Get Omi for Mac'), inTest ? findsOneWidget : findsNothing);
      expect(find.text('fallback'), inTest ? findsNothing : findsOneWidget);
      expect(exposures, [('mobile-home-mac-card', inTest ? 'test' : 'control')]);
      expect(SharedPreferencesUtil().getInt('homeDiscovery/mac/shows/$_uid'), inTest ? 1 : 0);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }

  _testHome('a rule at 100 percent counts no exposure', (tester) async {
    await seed(elapsed: 2);
    await mount(tester, recordExposure: (key, arm) => fail('No arm is drawn at 100 percent'));
    expect(find.text('Get Omi for Mac'), findsOneWidget);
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
        () => pumpHomeShell(
          tester,
          brightness: Brightness.light,
          providers: [ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks)],
        ),
      );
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
