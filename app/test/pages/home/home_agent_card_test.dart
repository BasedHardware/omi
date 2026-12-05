import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/widgets/home_agent_card.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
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
    testWidgets('two passive examples and seven agent logos lead to the Settings picker', (tester) async {
      var next = 0;
      final backend = FakeAgentBackend();
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await _pumpStep(tester, AiToolsStep(goNext: () => next++, gate: gate, service: backend.service()));
      expect(find.textContaining('Alex asked for pricing'), findsOneWidget);
      expect(find.textContaining('Steam Deck'), findsOneWidget);
      expect(find.text('Review draft'), findsNothing);
      expect(find.byType(Image), findsNWidgets(9)); // Seven logos and two notification senders.
      await tester.tap(find.textContaining('Alex asked for pricing'));
      await tester.pump();
      expect(find.byType(ConnectAgentPage), findsNothing);

      await tester.tap(find.byKey(const Key('ai_tools_choose')));
      await tester.pumpAndSettle();
      expect(find.byType(ConnectAgentPage), findsOneWidget);
      expect(find.byKey(const ValueKey('connect_agent_chatgpt')), findsOneWidget);
      expect(next, 0);
      expect(backend.created, isEmpty);
      expect(gate.aiTools, isNull);
      await tester.tap(find.byKey(const ValueKey('connect_agent_claude')));
      await tester.pumpAndSettle();
      expect(gate.aiTools, {AiTool.claude});
      // Close the Claude sheet, then navigate back from the picker.
      Navigator.of(tester.element(find.byType(ConnectAgentPage))).pop();
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('connect_agent_claude')), findsOneWidget);
      expect(next, 0);
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(next, 1);
      expect(gate.timeUntilEligible > Duration.zero, isTrue);
      expect(gate.aiTools, {AiTool.claude});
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
        await tester.tap(find.byKey(const Key('ai_tools_choose')));
        await tester.pumpAndSettle();
        final add = find.byKey(const ValueKey('connect_agent_add'));
        await tester.ensureVisible(add);
        await tester.tap(add);
        await tester.pumpAndSettle();
        expect(gate.aiTools, isNull);
        Navigator.of(tester.element(find.byKey(const ValueKey('add_agent_name')))).pop();
        await tester.pumpAndSettle();
        expect(gate.aiTools, isNull);
        await tester.tap(add);
        await tester.pumpAndSettle();
        await tester.enterText(find.byKey(const ValueKey('add_agent_name')), name);
        await tester.tap(find.byKey(const ValueKey('add_agent_continue')));
        await tester.pumpAndSettle();
        expect(gate.aiTools, {expected});
      });
    }

    testWidgets('Not now continues and defers only this account for one day', (tester) async {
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
