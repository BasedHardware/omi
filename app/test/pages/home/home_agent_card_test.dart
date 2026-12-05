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
      await tester.tap(find.text('Connect the AI tools you already use to Omi'));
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
    testWidgets('tapping an app records it, opens its setup at once and continues after', (tester) async {
      var next = 0;
      final opened = <AiToolChoice>[];
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await _pumpStep(
          tester, AiToolsStep(goNext: () => next++, gate: gate, openConnect: (_, c) async => opened.add(c)));
      await tester.tap(find.byKey(const ValueKey('ai_tools_claude')));
      await tester.pumpAndSettle();
      expect(opened, [AiToolChoice.claude]);
      expect(opened.single.start, ConnectAgentStart.claude);
      expect(next, 1);
      expect(gate.aiTools, {AiTool.claude});
    });

    testWidgets('an agent counts as a personal agent; Other opens the full list', (tester) async {
      final opened = <AiToolChoice>[];
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await _pumpStep(tester, AiToolsStep(goNext: () {}, gate: gate, openConnect: (_, c) async => opened.add(c)));
      await tester.tap(find.byKey(const ValueKey('ai_tools_hermes')));
      await tester.pumpAndSettle();
      expect(gate.aiTools, {AiTool.personalAgents});
      await tester.tap(find.byKey(const ValueKey('ai_tools_other')));
      await tester.pumpAndSettle();
      expect(opened.last.start, isNull);
      expect(gate.aiTools, {AiTool.other});
    });

    testWidgets('"I don\'t use AI tools" continues and keeps the Home card away', (tester) async {
      var next = 0;
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await _pumpStep(
          tester, AiToolsStep(goNext: () => next++, gate: gate, openConnect: (_, __) async => fail('no connect')));
      await tester.tap(find.byKey(const Key('ai_tools_none')));
      await tester.pump();
      expect(next, 1);
      expect(gate.aiTools, {AiTool.none});
      expect(gate.isDone, isTrue);
    });

    testWidgets('Skip records nothing', (tester) async {
      var next = 0;
      final gate = AgentCardGate(hasAnyConnection: () async => false);
      await _pumpStep(tester, AiToolsStep(goNext: () => next++, gate: gate));
      await tester.tap(find.byKey(const Key('ai_tools_skip')));
      await tester.pump();
      expect(next, 1);
      expect(gate.aiTools, isNull);
    });
  });
}
