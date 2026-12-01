// The one-time Connect AI page Home shows after the first day: one page for someone who does not
// use AI tools, nothing created until a tap inside a sheet, and the X says where to find it again.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/settings/connect_agent/connect_ai_prompt_page.dart';

import 'connect_agent_fixture.dart';

void main() {
  late List<(String, Map<String, dynamic>)> events;
  ConnectAiPromptOutcome? outcome;

  setUp(() {
    events = [];
    outcome = null;
  });

  /// Home with a button that presents the page, as Home's prompt queue does.
  Future<FakeAgentBackend> pumpHome(WidgetTester tester, FakeAgentBackend backend, {GlobalKey? gear}) async {
    usePhoneViewport(tester);
    await tester.pumpWidget(connectAgentHost(Builder(
      builder: (context) => Scaffold(
        appBar: gear == null
            ? null
            : AppBar(actions: [IconButton(key: gear, icon: const Icon(Icons.settings), onPressed: () {})]),
        body: Center(
          child: TextButton(
            onPressed: () async {
              outcome = await ConnectAiPromptPage.present(
                context,
                service: backend.service(),
                track: (event, properties) => events.add((event, properties)),
                settingsAnchor: gear,
              );
            },
            child: const Text('present'),
          ),
        ),
      ),
    )));
    await tester.tap(find.text('present'));
    await settle(tester);
    return backend;
  }

  testWidgets('offers ChatGPT, Claude and another agent, and makes nothing on its own', (tester) async {
    final backend = await pumpHome(tester, FakeAgentBackend());
    expect(find.text('Bring Omi into the AI you already use'), findsOneWidget);
    for (final text in ['ChatGPT', 'One tap', 'Claude', 'About a minute', 'Grok Bot', 'Hermes', 'Other Agent']) {
      expect(find.text(text), findsOneWidget, reason: text);
    }
    expect(find.text("I Don't Use AI Tools"), findsOneWidget);
    expect(backend.created, isEmpty);
    expect(events.first.$1, 'Connect AI Prompt Shown');
  });

  testWidgets("I Don't Use AI Tools closes the single page without a Settings hint", (tester) async {
    final backend = await pumpHome(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_ai_prompt_no_ai_tools')));
    await settle(tester);
    expect(outcome, ConnectAiPromptOutcome.noAiTools);
    expect(find.text('Bring Omi into the AI you already use'), findsNothing);
    expect(find.textContaining('Settings'), findsNothing);
    expect(backend.created, isEmpty);
    expect(events.last.$1, 'Connect AI Prompt Closed');
    expect(events.last.$2['outcome'], 'no_ai_tools');
  });

  testWidgets('the X closes it and says it lives in Settings', (tester) async {
    await pumpHome(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_ai_prompt_close')));
    await settle(tester);
    expect(outcome, ConnectAiPromptOutcome.dismissed);
    expect(find.text('You can connect anytime in Settings › Connect an Agent.'), findsOneWidget);
    expect(events.last.$2['outcome'], 'dismissed');
  });

  testWidgets('with the Settings gear on screen, the X points at it instead of a notice', (tester) async {
    final gear = GlobalKey();
    await pumpHome(tester, FakeAgentBackend(), gear: gear);
    await tester.tap(find.byKey(const ValueKey('connect_ai_prompt_close')));
    await settle(tester);
    // Presenting lasts until the callout is gone, so nothing else in the prompt queue covers it.
    expect(outcome, isNull);
    expect(find.text('Connect ChatGPT, Claude, or your agents anytime in Settings.'), findsOneWidget);
    expect(find.text('You can connect anytime in Settings › Connect an Agent.'), findsNothing);
    // The bubble sits under the gear.
    final bubble = tester.getTopLeft(find.text('Connect ChatGPT, Claude, or your agents anytime in Settings.'));
    expect(bubble.dy, greaterThan(tester.getBottomLeft(find.byKey(gear)).dy));
    await tester.tap(find.byKey(const ValueKey('settings_gear_hint_got_it')));
    await settle(tester);
    expect(find.text('Connect ChatGPT, Claude, or your agents anytime in Settings.'), findsNothing);
    expect(outcome, ConnectAiPromptOutcome.dismissed);
  });

  testWidgets('the bar shows the page name once the headline scrolls away', (tester) async {
    await pumpHome(tester, FakeAgentBackend());
    double titleOpacity() => tester
        .widget<AnimatedOpacity>(
            find.ancestor(of: find.text('Connect an Agent'), matching: find.byType(AnimatedOpacity)))
        .opacity;
    expect(titleOpacity(), 0);
    await tester.drag(find.byType(ListView), const Offset(0, -300));
    await settle(tester);
    expect(titleOpacity(), 1);
  });

  testWidgets('with something connected, the X closes like Done: no Settings callout', (tester) async {
    final gear = GlobalKey();
    await pumpHome(tester, FakeAgentBackend(chatGptConnected: true), gear: gear);
    await tester.tap(find.byKey(const ValueKey('connect_ai_prompt_close')));
    await settle(tester);
    expect(outcome, ConnectAiPromptOutcome.connected);
    expect(find.text('Connect ChatGPT, Claude, or your agents anytime in Settings.'), findsNothing);
    expect(events.last.$2['outcome'], 'connected');
  });

  testWidgets('a double tap on Got It closes the callout once and leaves Home', (tester) async {
    final gear = GlobalKey();
    await pumpHome(tester, FakeAgentBackend(), gear: gear);
    await tester.tap(find.byKey(const ValueKey('connect_ai_prompt_close')));
    await settle(tester);
    final gotIt = find.byKey(const ValueKey('settings_gear_hint_got_it'));
    await tester.tap(gotIt);
    await tester.tap(gotIt, warnIfMissed: false);
    await settle(tester);
    expect(find.text('present'), findsOneWidget);
    expect(outcome, ConnectAiPromptOutcome.dismissed);
  });

  testWidgets('once something is connected the footer is Done', (tester) async {
    await pumpHome(tester, FakeAgentBackend(claudeConnected: true));
    expect(find.text('Connected'), findsOneWidget);
    expect(find.text("I Don't Use AI Tools"), findsNothing);
    await tester.tap(find.byKey(const ValueKey('connect_ai_prompt_done')));
    await settle(tester);
    expect(outcome, ConnectAiPromptOutcome.connected);
    expect(find.textContaining('Settings'), findsNothing);
    expect(events.last.$2, containsPair('claude', true));
  });

  testWidgets('Claude copies the server URL; the agent key is made only on Copy Prompt', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpHome(tester, FakeAgentBackend());

    await tester.tap(find.byKey(const ValueKey('connect_ai_prompt_claude')));
    await settle(tester);
    expect(find.text('Connect Claude'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('connect_claude_open')));
    await settle(tester);
    expect(copied, ['https://api.omi.me/v1/mcp']);
    expect(backend.created, isEmpty);
    // url_launcher has no platform in tests, so Claude "could not open" and the sheet stays.
    await tester.tapAt(const Offset(195, 20)); // the scrim
    await settle(tester);

    final grokBot = find.byKey(const ValueKey('connect_ai_prompt_agent_grokBot'));
    await tester.ensureVisible(grokBot);
    await tester.tap(grokBot);
    await settle(tester);
    expect(find.text('Connect Grok Bot'), findsOneWidget);
    expect(backend.created, isEmpty);
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await settle(tester);
    // Each agent gets its own key, so it can be revoked on its own.
    expect(backend.created, ['Grok Bot (Omi app)']);
    expect(copied.last, contains(fakeAgentLink));
    expect(events.map((e) => e.$2['option']).whereType<String>(), ['claude', 'agent']);
    expect(events.last.$2['agent'], 'grokBot');
  });
}
