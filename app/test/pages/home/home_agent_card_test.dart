import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/widgets/home_agent_card.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';

import '../settings/connect_agent/connect_agent_fixture.dart';

Widget _host(Widget child) => MaterialApp(
      theme: buildOmiTheme(brightness: Brightness.dark),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: ListView(children: [child])),
    );

/// The onboarding step fills a phone-sized screen, like in the flow.
Future<void> _pumpStep(WidgetTester tester, Widget step) async {
  tester.view.physicalSize = const Size(390, 1000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(MaterialApp(
    theme: buildOmiTheme(brightness: Brightness.dark),
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    home: Scaffold(body: step),
  ));
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'u1';
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
  });

  const fallback = Text('fallback');

  group('Home agent card', () {
    testWidgets('shows with a conversation and nothing connected; Connect opens the page', (tester) async {
      var opened = 0;
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await tester.pumpWidget(_host(HomeAgentCard(
        fallback: fallback,
        gate: gate,
        hasConversation: true,
        openConnect: (_) async => opened++,
      )));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('home_agent_card')), findsOneWidget);
      expect(find.text('fallback'), findsNothing);
      await tester.tap(find.text('Connect Omi to your AI agents'));
      await tester.pumpAndSettle();
      expect(opened, 1);
    });

    testWidgets('with an Omi pendant it teaches the press and starts ChatGPT; the X closes it for good',
        (tester) async {
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await tester.pumpWidget(ChangeNotifierProvider<IntegrationProvider>.value(
        value: unconnectedApps(),
        child: _host(HomeAgentCard(fallback: fallback, gate: gate, hasConversation: true, ownsPendant: true)),
      ));
      await tester.pumpAndSettle();
      expect(find.text('Connect once, then press and talk'), findsOneWidget);
      expect(find.byType(AgentLogo), findsOneWidget);
      await tester.tap(find.text('Press your Omi, ask ChatGPT'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      expect(tester.widget<IntegrationsPage>(find.byType(IntegrationsPage)).start, HostedAgent.chatGpt);
      tester.state<NavigatorState>(find.byType(Navigator).first).pop();
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('home-setup-dismiss')));
      await tester.pumpAndSettle();
      expect(gate.isDone, isTrue);
      expect(find.byKey(const ValueKey('home_agent_card')), findsNothing);
      await tester.pumpAndSettle(const Duration(seconds: 5));
    });

    testWidgets('a title from the rule keeps the plain card', (tester) async {
      await tester.pumpWidget(_host(HomeAgentCard(
        fallback: fallback,
        gate: AgentCardGate(hasAnyConnection: () async => false),
        hasConversation: true,
        ownsPendant: true,
        title: 'From the rule',
      )));
      await tester.pumpAndSettle();
      expect(find.text('From the rule'), findsOneWidget);
      expect(find.text('Connect once, then press and talk'), findsNothing);
      expect(find.byType(AgentLogo), findsNothing);
    });

    testWidgets('no conversation yet, or something connected: the fallback holds the slot', (tester) async {
      await tester.pumpWidget(_host(HomeAgentCard(
        fallback: fallback,
        gate: AgentCardGate(hasAnyConnection: () async => false),
        hasConversation: false,
      )));
      await tester.pumpAndSettle();
      expect(find.text('fallback'), findsOneWidget);

      final connected = AgentCardGate(hasAnyConnection: () async => true);
      await tester.pumpWidget(_host(HomeAgentCard(fallback: fallback, gate: connected, hasConversation: true)));
      await tester.pumpAndSettle();
      expect(find.text('fallback'), findsOneWidget);
      expect(connected.isDone, isTrue);
    });

    testWidgets('swiping it away retires it and says where Connect an Agent lives', (tester) async {
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await tester.pumpWidget(_host(HomeAgentCard(fallback: fallback, gate: gate, hasConversation: true)));
      await tester.pumpAndSettle();
      await tester.drag(find.byKey(const ValueKey('home_agent_card')), const Offset(-500, 0));
      await tester.pumpAndSettle();
      expect(gate.isDone, isTrue);
      expect(find.byKey(const ValueKey('home_agent_card')), findsNothing);
      expect(find.text('fallback'), findsOneWidget);
      // No gear on screen: a plain notice instead of the callout.
      expect(find.text('Connect ChatGPT, Claude, or your agents anytime in Settings.'), findsOneWidget);
      await tester.pumpAndSettle(const Duration(seconds: 5));
    });
  });

  group('onboarding AI tools step', () {
    final en = lookupAppLocalizations(const Locale('en'));

    testWidgets('examples arrive in a stack over a grid of the apps', (tester) async {
      await _pumpStep(tester, AiToolsStep(goNext: () {}, random: Random(1)));
      final lines = agentExamples(en);
      Iterable<String> shown() =>
          tester.widgetList<Text>(find.byType(Text)).map((t) => t.data).whereType<String>().where(lines.contains);
      expect(find.text('Give your AI a memory'), findsOneWidget);
      final semantics = tester.ensureSemantics();
      for (final choice in AiToolChoice.all) {
        final tile = find.byKey(ValueKey('ai_tools_${choice.id}'));
        expect(tile, findsOneWidget);
        // A screen reader's double-tap must open the setup, not just announce a button.
        expect(tester.getSemantics(tile).getSemanticsData().hasAction(SemanticsAction.tap), isTrue);
      }
      semantics.dispose();
      expect(shown(), hasLength(1));
      final first = shown().single;

      await tester.pump(agentExampleMaxGap);
      await tester.pump(const Duration(seconds: 1));
      expect(shown().length, greaterThan(1));
      expect(shown().toSet().length, shown().length);
      expect(shown(), contains(first));

      // Old cards leave once they have faded behind the stack.
      for (var i = 0; i < 8; i++) {
        await tester.pump(agentExampleMaxGap);
      }
      expect(shown().length, lessThanOrEqualTo(4));
      await tester.pump(const Duration(seconds: 1));
    });

    testWidgets('every line shows once before any repeats, never from the last two senders, every 1.1-2.5 s',
        (tester) async {
      final shown = <(AiToolChoice, int)>[];
      await tester.pumpWidget(_host(AgentExampleStack(random: Random(7), onShow: (s, l) => shown.add((s, l)))));
      const window = Duration(seconds: 150);
      await tester.pump(window);
      final count = agentExamples(en).length;
      final arrivals = shown.length - 1; // The first is there on arrival.
      expect(arrivals, greaterThanOrEqualTo(window.inMilliseconds ~/ agentExampleMaxGap.inMilliseconds));
      expect(arrivals, lessThanOrEqualTo(window.inMilliseconds ~/ agentExampleMinGap.inMilliseconds));
      expect(shown.length, greaterThan(count));
      expect(shown.take(count).map((e) => e.$2).toSet(), hasLength(count));
      expect(shown[count].$2, isNot(shown[count - 1].$2));
      for (var i = 2; i < shown.length; i++) {
        expect([shown[i - 1].$1, shown[i - 2].$1], isNot(contains(shown[i].$1)));
      }
      expect(shown.map((e) => e.$1), isNot(contains(AiToolChoice.other)));
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Reduce Motion holds one example still', (tester) async {
      final shown = <int>[];
      await tester.pumpWidget(_host(MediaQuery(
        data: const MediaQueryData(disableAnimations: true),
        child: AgentExampleStack(onShow: (_, l) => shown.add(l)),
      )));
      await tester.pump(const Duration(seconds: 30));
      expect(shown, hasLength(1));
    });

    testWidgets('tapping an app opens its setup at once, records it and continues after', (tester) async {
      var next = 0;
      final backend = FakeAgentBackend();
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await _pumpStep(tester, AiToolsStep(goNext: () => next++, gate: gate, service: backend.service()));
      await tester.tap(find.byKey(const ValueKey('ai_tools_instinct')));
      await tester.pumpAndSettle();
      expect(find.byType(IntegrationsPage), findsOneWidget);
      expect(find.text('Connect Instinct'), findsOneWidget);
      expect(gate.aiTools, {AiTool.personalAgents});
      expect(next, 0);
      Navigator.of(tester.element(find.byType(IntegrationsPage))).popUntil((route) => route.isFirst);
      await tester.pumpAndSettle();
      expect(next, 1);
      expect(gate.timeUntilEligible > Duration.zero, isTrue);
    });

    testWidgets('Other opens the full list and records nothing until an agent is chosen', (tester) async {
      final backend = FakeAgentBackend();
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await _pumpStep(tester, AiToolsStep(goNext: () {}, gate: gate, service: backend.service()));
      await tester.tap(find.byKey(const ValueKey('ai_tools_other')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('connect_agent_chatgpt')), findsOneWidget);
      expect(find.text('Apps'), findsNothing, reason: 'this step asks about agents only');
      expect(gate.aiTools, isNull);
      await tester.tap(find.byKey(const ValueKey('connect_agent_claude')));
      await tester.pumpAndSettle();
      expect(gate.aiTools, {AiTool.claude});
    });

    testWidgets('"I don\'t use AI tools" continues and keeps the Home card away', (tester) async {
      var next = 0;
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await _pumpStep(tester, AiToolsStep(goNext: () => next++, gate: gate));
      await tester.tap(find.byKey(const Key('ai_tools_none')));
      await tester.pump();
      expect(next, 1);
      expect(gate.aiTools, {AiTool.none});
      expect(gate.isDone, isTrue);
    });

    for (final (name, expected) in [
      ('Duet', AiTool.claude),
      ('Instinct', AiTool.personalAgents),
      ('My agent', AiTool.other)
    ]) {
      testWidgets('canceling Add leaves the answer open and accepting $name records the resolved agent',
          (tester) async {
        final backend = FakeAgentBackend();
        final gate = AgentCardGate(hasAnyConnection: () async => false);
        await _pumpStep(tester, AiToolsStep(goNext: () {}, gate: gate, service: backend.service()));
        await tester.tap(find.byKey(const ValueKey('ai_tools_other')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('more_agents')));
        await tester.pumpAndSettle();
        final add = find.byKey(const ValueKey('connect_agent_add'));
        await tester.ensureVisible(add);
        await tester.pumpAndSettle();
        await tester.tap(add);
        await tester.pumpAndSettle();
        expect(gate.aiTools, isNull);
        Navigator.of(tester.element(find.byKey(const ValueKey('add_agent_name')))).pop();
        await tester.pumpAndSettle();
        expect(gate.aiTools, isNull);
        await tester.ensureVisible(add);
        await tester.pumpAndSettle();
        await tester.tap(add);
        await tester.pumpAndSettle();
        await tester.enterText(find.byKey(const ValueKey('add_agent_name')), name);
        await tester.tap(find.byKey(const ValueKey('add_agent_continue')));
        await tester.pumpAndSettle();
        expect(gate.aiTools, {expected});
      });
    }

    testWidgets('Skip continues and defers only this account for one day', (tester) async {
      var next = 0;
      var now = DateTime.utc(2026, 12, 5, 22);
      final gate = AgentCardGate(hasAnyConnection: () async => false, now: () => now);
      await _pumpStep(tester, AiToolsStep(goNext: () => next++, gate: gate));
      await tester.tap(find.byKey(const Key('ai_tools_skip')));
      await tester.pump();
      expect(next, 1);
      expect(gate.aiTools, isNull);
      expect(gate.isDone, isFalse);
      await tester.pumpWidget(_host(HomeAgentCard(fallback: fallback, hasConversation: true, gate: gate)));
      await tester.pumpAndSettle();
      expect(find.text('fallback'), findsOneWidget);
      SharedPreferencesUtil().uid = 'other';
      expect(gate.timeUntilEligible > Duration.zero, isFalse);
      SharedPreferencesUtil().uid = 'u1';
      now = now.add(const Duration(hours: 24));
      expect(gate.timeUntilEligible > Duration.zero, isFalse);
      await tester.pump(const Duration(hours: 24));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('home_agent_card')), findsOneWidget);
    });
  });
}
