import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/pages/chat/widgets/user_message.dart';
import 'package:omi/pages/settings/connect_agent/agent_page.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/ui/ui.dart';

import '../../../support/test_browser.dart';
import 'connect_agent_fixture.dart';

/// Who answers the pendant button: how an agent gets it, how the person switches it, and what a test says.
void main() {
  final used = DateTime.utc(2026, 10, 15);
  const button = ValueKey('pendant_button_switch');
  const setUpButton = ValueKey('pendant_button_set_up');
  const test = ValueKey('pendant_button_test');
  const webhook = {'mode': 'webhook', 'ready': true, 'listening': false};
  const listening = {'mode': 'long_poll', 'ready': true, 'listening': true};
  const away = {'mode': 'long_poll', 'ready': true, 'listening': false};
  const answers = 'Answers your pendant button';
  final routineToken = 'sk-ant-oat01-${'a' * 48}';
  const routineId = 'trig_01AbCdEfGh';
  const routineLink = 'https://api.anthropic.com/v1/claude_code/routines/$routineId/fire';

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'u1'});
    await SharedPreferencesUtil.init();
    LeadAgentState.instance = LeadAgentState(load: () async => null);
    addTearDown(() => LeadAgentState.instance = LeadAgentState());
  });

  Future<FakeAgentBackend> pumpPage(WidgetTester tester, FakeAgentBackend backend) async {
    useTallViewport(tester);
    await tester.pumpWidget(connectAgentHost(IntegrationsPage(service: backend.service())));
    await settle(tester);
    return backend;
  }

  Finder row(String id) => find.byKey(ValueKey('connect_agent_$id'));

  Finder within(Finder parent, String text) => find.descendant(of: parent, matching: find.text(text));

  Future<void> tap(WidgetTester tester, Finder finder) async {
    await tester.tap(finder);
    await settle(tester);
  }

  Future<void> tapKey(WidgetTester tester, String key) => tap(tester, find.byKey(ValueKey(key)));

  /// The next look at what is connected, while a setup is open.
  Future<void> nextCheck(WidgetTester tester) async {
    await tester.pump(const Duration(seconds: 5));
    await settle(tester);
  }

  Future<void> goBack(WidgetTester tester) async {
    await tester.pageBack();
    await settle(tester);
  }

  void openLinks() {
    final browser = TestBrowser()..install();
    addTearDown(browser.dispose);
  }

  testWidgets('the agent with the button says so; the others are just connected', (tester) async {
    Future<void> expectStatus(Map<String, dynamic>? inbox,
        {required bool lead, required String text, Color? dot}) async {
      await tester.pumpWidget(const SizedBox());
      await pumpPage(
        tester,
        FakeAgentBackend(
          keys: {'OpenClaw': used},
          leadAgentId: lead ? 'key-OpenClaw' : null,
          voiceInbox: {if (inbox != null) 'OpenClaw': inbox},
        ),
      );
      expect(within(row('openClaw'), text), findsOneWidget, reason: '$inbox lead=$lead');
      final dots = find.descendant(of: row('openClaw'), matching: find.byType(OmiStatusDot));
      expect(dot == null ? dots.evaluate().length : tester.widget<OmiStatusDot>(dots).color, dot ?? 0);
    }

    // An agent that is away gets the question once it is back, so it still answers.
    for (final inbox in [webhook, listening, away]) {
      await expectStatus(inbox, lead: true, text: answers, dot: OmiPalette.dark.success);
      await expectStatus(inbox, lead: false, text: 'Connected');
    }
    await expectStatus(null, lead: true, text: 'Needs voice setup', dot: OmiPalette.dark.warning);
    await expectStatus(null, lead: false, text: 'Connected');
  });

  testWidgets('ChatGPT gets the button once its message is sent, and Undo gives it back', (tester) async {
    captureClipboard(tester);
    openLinks();
    final backend = await pumpPage(tester, FakeAgentBackend(chatGptConnected: true));
    await tap(tester, row('chatgpt'));
    await tap(tester, find.byKey(setUpButton));
    await tapKey(tester, 'connect_chatgpt_open');
    backend.setUpHosted(HostedAgent.chatGpt);
    await nextCheck(tester);
    expect(find.byKey(const ValueKey('connect_chatgpt_open')), findsNothing, reason: 'the sheet closed by itself');
    expect(find.text('Press once to talk to ChatGPT'), findsWidgets);
    expect(tester.widget<OmiSwitch>(find.byType(OmiSwitch)).value, isTrue);
    expect(LeadAgentState.instance.isActive, isTrue);
    expect(backend.leadAgentWrites, isEmpty, reason: 'the server gave it the button');

    await tap(tester, find.text('Undo'));
    expect(backend.leadAgentWrites, [null]);
    expect(tester.widget<OmiSwitch>(find.byType(OmiSwitch)).value, isFalse);
    expect(LeadAgentState.instance.isActive, isFalse);
    await goBack(tester);
    expect(within(row('chatgpt'), 'Connected'), findsOneWidget);
  });

  testWidgets('an agent set up from the list leaves the button with the one the person chose', (tester) async {
    captureClipboard(tester);
    openLinks();
    final backend = await pumpPage(tester,
        FakeAgentBackend(keys: {'OpenClaw': used}, voiceInbox: {'OpenClaw': webhook})..chatGptConnected = false);
    await tap(tester, row('openClaw'));
    await tap(tester, find.byKey(button));
    expect(backend.leadAgentWrites, ['key-OpenClaw']);
    await goBack(tester);
    await tap(tester, row('chatgpt'));
    await tapKey(tester, 'connect_chatgpt_open');
    backend
      ..chatGptConnected = true
      ..setUpHosted(HostedAgent.chatGpt);
    await nextCheck(tester);
    expect(find.text('Connected to ChatGPT'), findsOneWidget);
    expect(find.text('Undo'), findsNothing);
    expect(within(row('openClaw'), answers), findsOneWidget);
    expect(within(row('chatgpt'), 'Connected'), findsOneWidget);
  });

  testWidgets("an agent's own switch gives it the button and takes it back", (tester) async {
    final backend = await pumpPage(
      tester,
      FakeAgentBackend(
        keys: {'OpenClaw': used, 'Hermes': used},
        leadAgentId: 'key-Hermes',
        voiceInbox: {'OpenClaw': webhook, 'Hermes': listening},
      ),
    );
    await tap(tester, row('openClaw'));
    expect(find.byKey(test), findsNothing, reason: 'a test would reach Hermes');
    await tap(tester, find.byKey(button));
    expect(backend.leadAgentWrites, ['key-OpenClaw']);
    expect(find.byKey(test), findsOneWidget);
    expect(LeadAgentState.instance.keyIdFor('u1'), 'key-OpenClaw');
    await goBack(tester);
    expect(within(row('openClaw'), answers), findsOneWidget);
    expect(within(row('hermes'), 'Connected'), findsOneWidget);

    await tap(tester, row('openClaw'));
    await tap(tester, find.byKey(button));
    expect(backend.leadAgentWrites, ['key-OpenClaw', null]);
    expect(LeadAgentState.instance.isActive, isFalse);
    await goBack(tester);
    expect(find.text(answers), findsNothing);
  });

  testWidgets('a refused choice says so and puts the old one back', (tester) async {
    final backend =
        await pumpPage(tester, FakeAgentBackend(keys: {'OpenClaw': used}, voiceInbox: {'OpenClaw': webhook}));
    await tap(tester, row('openClaw'));
    backend.failLeadAgent = true;
    await tap(tester, find.byKey(button));
    expect(tester.widget<OmiSwitch>(find.byType(OmiSwitch)).value, isFalse);
    backend.failLeadAgent = false;
    await tap(tester, find.text('Try Again'));
    expect(backend.leadAgentWrites, ['key-OpenClaw']);
    expect(tester.widget<OmiSwitch>(find.byType(OmiSwitch)).value, isTrue);
  });

  testWidgets('Send Test says what happened', (tester) async {
    final backend = await pumpPage(
      tester,
      FakeAgentBackend(keys: {'OpenClaw': used}, leadAgentId: 'key-OpenClaw', voiceInbox: {'OpenClaw': webhook}),
    );
    await tap(tester, row('openClaw'));
    Future<void> expectResult(Future<LeadAgentTestResult> Function() answer, String text) async {
      backend.leadAgentTest = answer;
      await tap(tester, find.byKey(test));
      expect(within(find.byKey(test), text), findsOneWidget);
    }

    Future<void> expectError(String error, String text) => expectResult(
        () async => LeadAgentTestResult(ok: false, mode: 'webhook', error: error, latencyMs: 9, agentName: 'OpenClaw'),
        text);

    await expectResult(
        () async => const LeadAgentTestResult(ok: true, mode: 'webhook', latencyMs: 143), 'Delivered in 143 ms');
    await expectResult(() async => const LeadAgentTestResult(ok: true, mode: 'webhook'), 'Delivered');
    await expectResult(
        () async => const LeadAgentTestResult(ok: true, mode: 'long_poll', latencyMs: 3, agentName: 'OpenClaw'),
        'Sent to OpenClaw');
    expect(find.textContaining(' ms'), findsNothing, reason: 'long poll has no round trip to time');
    await expectError('not_configured', 'Voice inbox not configured yet');
    await expectError('not_listening', 'Agent not listening right now');
    await expectError('wake_unavailable', 'Wake service unavailable — try again');
    await expectError('timeout', 'Timed out waiting for webhook');
    await expectError('webhook_url_rejected', 'Webhook URL rejected');
    await expectError('HTTP 502', 'Webhook returned 502');
    await expectError('ConnectError', "Couldn't send the test. Try again.");
    await expectResult(
        () async => throw const LeadAgentTestException(429), 'Too many tests. Wait a minute and try again.');
    await expectResult(() async => throw const LeadAgentTestException(null), "Couldn't send the test. Try again.");
    expect(backend.leadAgentTests, 12);
    expect(backend.leadAgentWrites, isEmpty);
  });

  testWidgets('a ChatGPT test that fails never talks about a webhook', (tester) async {
    await pumpPage(
      tester,
      FakeAgentBackend(
        chatGptConnected: true,
        readyHosted: {HostedAgent.chatGpt},
        leadAgentId: HostedAgent.chatGpt.id,
      )..leadAgentTest = () async => const LeadAgentTestResult(ok: false, mode: 'webhook', error: 'HTTP 410'),
    );
    await tap(tester, row('chatgpt'));
    await tap(tester, find.byKey(test));
    expect(within(find.byKey(test), "Couldn't send the test. Try again."), findsOneWidget);
  });

  testWidgets('one test runs at a time, and its result goes when the button does', (tester) async {
    final answer = Completer<LeadAgentTestResult>();
    final backend = await pumpPage(
      tester,
      FakeAgentBackend(keys: {'OpenClaw': used}, leadAgentId: 'key-OpenClaw', voiceInbox: {'OpenClaw': webhook})
        ..leadAgentTest = () => answer.future,
    );
    await tap(tester, row('openClaw'));
    await tap(tester, find.byKey(test));
    expect(find.descendant(of: find.byKey(test), matching: find.byType(OmiSpinner)), findsOneWidget);
    await tester.tap(find.byKey(test), warnIfMissed: false);
    expect(backend.leadAgentTests, 1);
    answer.complete(const LeadAgentTestResult(ok: true, mode: 'webhook', latencyMs: 143));
    await settle(tester);
    expect(find.text('Delivered in 143 ms'), findsOneWidget);
    await tap(tester, find.byKey(button));
    await tap(tester, find.byKey(button));
    expect(find.byKey(test), findsOneWidget);
    expect(find.text('Delivered in 143 ms'), findsNothing);
  });

  testWidgets('a connected agent without voice gets the prompt it still needs, then the button', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpPage(
      tester,
      FakeAgentBackend(keys: {'OpenClaw': used, 'Hermes': used}, voiceInbox: {'Hermes': webhook}),
    );
    // The person chose Hermes before, so setting OpenClaw up does not move the button on the server.
    await tap(tester, row('hermes'));
    await tap(tester, find.byKey(button));
    await goBack(tester);

    await tap(tester, row('openClaw'));
    expect(find.byType(OmiSwitch), findsNothing);
    await tap(tester, find.byKey(setUpButton));
    await tapKey(tester, 'lead_agent_copy_setup');
    expect(copied.single, contains('https://api.omi.me/v1/mcp/voice-inbox/guide'));
    expect(copied.single, startsWith('OpenClaw, '));
    expect(copied.single, contains('starting with `omi_mcp_ab`'));
    expect(backend.created, isEmpty, reason: 'it uses the key it already has');

    backend.useKey('key-OpenClaw', used, voiceInbox: listening);
    await nextCheck(tester);
    expect(find.byKey(const ValueKey('lead_agent_copy_setup')), findsNothing);
    // They asked for it on OpenClaw's own page, so it gets the button even from Hermes.
    expect(backend.leadAgentWrites, ['key-Hermes', 'key-OpenClaw']);
    expect(tester.widget<OmiSwitch>(find.byType(OmiSwitch)).value, isTrue);
  });

  testWidgets('an agent that has not used its key yet offers no button', (tester) async {
    await pumpPage(tester, FakeAgentBackend(keys: {'Codex': null}));
    await tap(tester, row('custom_codex'));
    expect(find.byType(AgentPage), findsOneWidget);
    expect(find.byKey(setUpButton), findsNothing);
    expect(find.byKey(button), findsNothing);
  });

  testWidgets('a key made elsewhere that set up voice is listed and can be revoked', (tester) async {
    const manual = 'manual_key-Grok bot hosted';
    final backend = await pumpPage(
      tester,
      FakeAgentBackend(
        keys: {'Grok Bot': used, 'Grok bot hosted': used, 'Dev script': used},
        manualKeys: {'Grok bot hosted', 'Dev script'},
        leadAgentId: 'key-Grok bot hosted',
        voiceInbox: {'Grok bot hosted': webhook},
      ),
    );
    expect(within(row(manual), answers), findsOneWidget);
    expect(within(row('grokBot'), 'Connected'), findsOneWidget);
    expect(find.text('Dev script'), findsNothing, reason: 'it never set up voice');
    await tap(tester, row(manual));
    expect(find.byKey(const ValueKey('agent_key_reconnect')), findsNothing, reason: 'it would make a second key');
    await tapKey(tester, 'agent_disconnect');
    await tap(tester, find.text('Revoke').last);
    expect(backend.revokedKeys, ['key-Grok bot hosted']);
    expect(find.text('Grok bot hosted'), findsNothing);
    expect(find.text(answers), findsNothing);
  });

  testWidgets('Instinct cannot listen, so its row, page and prompt never mention the button', (tester) async {
    await pumpPage(
      tester,
      FakeAgentBackend(
        keys: {'Instinct': used, 'Hermes': used},
        voiceInbox: {'Instinct': listening, 'Hermes': listening},
      ),
    );
    await tap(tester, row('instinct'));
    expect(find.text('Pendant Button'), findsNothing);
    await tapKey(tester, 'agent_key_reconnect');
    expect(find.textContaining('Connect yourself to my Omi account'), findsOneWidget);
    expect(find.textContaining('voice-inbox'), findsNothing);
    await tester.tapAt(const Offset(195, 10)); // the scrim
    await settle(tester);
    await goBack(tester);
    await tap(tester, row('hermes'));
    expect(find.text('Pendant Button'), findsOneWidget);
    await tapKey(tester, 'agent_key_reconnect');
    expect(find.textContaining('voice-inbox'), findsOneWidget);
  });

  group('Claude', () {
    testWidgets('connects first, then its routine takes the button', (tester) async {
      String? clipboard;
      final copied = captureClipboard(tester, pasted: () => clipboard);
      openLinks();
      final backend = await pumpPage(tester, FakeAgentBackend());
      await tap(tester, row('claude'));
      await tapKey(tester, 'connect_claude_open');
      expect(copied, ['https://api.omi.me/v1/mcp']);
      backend.claudeConnected = true;
      await nextCheck(tester);

      await tapKey(tester, 'connect_claude_open_routine');
      expect(backend.setups, ['claude']);
      expect(copied.last, 'message for claude');
      clipboard = routineToken;
      await tapKey(tester, 'connect_claude_paste');
      expect(find.byIcon(Icons.check), findsNWidgets(3), reason: 'the token is in; the address is left');
      clipboard = routineLink;
      await tapKey(tester, 'connect_claude_paste');
      expect(backend.claudePastes, ['$routineToken\n$routineId']);
      expect(find.byKey(const ValueKey('connect_claude_paste')), findsNothing, reason: 'the sheet closed by itself');
      expect(find.text('Press once to talk to Claude'), findsOneWidget);
      expect(within(row('claude'), answers), findsOneWidget);
    });

    testWidgets('both can be pasted at once', (tester) async {
      captureClipboard(tester, pasted: () => 'curl $routineLink -H "Authorization: Bearer $routineToken"');
      final backend = await pumpPage(tester, FakeAgentBackend(claudeConnected: true));
      await tap(tester, row('claude'));
      await tap(tester, find.byKey(setUpButton));
      await tapKey(tester, 'connect_claude_paste');
      expect(backend.claudePastes, ['$routineToken\n$routineId'], reason: 'nothing else that was copied');
      expect(tester.widget<OmiSwitch>(find.byType(OmiSwitch)).value, isTrue);
    });

    testWidgets('says what was wrong with a paste, and starts clean after a refusal', (tester) async {
      String? clipboard;
      captureClipboard(tester, pasted: () => clipboard);
      final backend = await pumpPage(tester, FakeAgentBackend(claudeConnected: true)..rejectClaudeRoutine = true);
      await tap(tester, row('claude'));
      await tap(tester, find.byKey(setUpButton));
      Future<void> paste(String? text, String? problem) async {
        clipboard = text;
        await tapKey(tester, 'connect_claude_paste');
        if (problem != null) expect(find.text(problem), findsOneWidget);
      }

      await paste('', 'Nothing to paste yet. Copy it in Claude first.');
      expect(backend.claudePastes, isEmpty);
      await paste('hello', "That isn't the token. Copy it in Claude, then paste it here.");
      await paste(routineToken, null);
      await paste(
          'https://claude.ai/code/routines/new', "That isn't the API link. Copy it in Claude, then paste it here.");
      await paste(routineLink, "Claude didn't accept that token. Make a new one in Claude and paste it.");
      expect(find.byIcon(Icons.check), findsNothing);

      backend.rejectClaudeRoutine = false;
      final newToken = 'sk-ant-oat01-${'b' * 48}';
      await paste(routineLink, "That isn't the token. Copy it in Claude, then paste it here.");
      await paste(newToken, null);
      expect(backend.claudePastes, ['$routineToken\n$routineId', '$newToken\n$routineId'],
          reason: 'the refused token is not sent again');
      expect(find.byKey(const ValueKey('connect_claude_paste')), findsNothing);
      expect(backend.leadAgentId, HostedAgent.claude.id);
    });

    testWidgets('a paste that is something else stays on the phone and is forgotten', (tester) async {
      String? clipboard;
      captureClipboard(tester, pasted: () => clipboard);
      final backend = await pumpPage(tester, FakeAgentBackend(claudeConnected: true));
      await tap(tester, row('claude'));
      await tap(tester, find.byKey(setUpButton));
      for (final text in ['my bank password', 'a letter to $routineToken from me', 'more of it', routineLink]) {
        clipboard = text;
        await tapKey(tester, 'connect_claude_paste');
      }
      expect(backend.claudePastes, ['$routineToken\n$routineId']);
    });

    testWidgets('a newer token replaces the one before it', (tester) async {
      String? clipboard;
      captureClipboard(tester, pasted: () => clipboard);
      final backend = await pumpPage(tester, FakeAgentBackend(claudeConnected: true));
      await tap(tester, row('claude'));
      await tap(tester, find.byKey(setUpButton));
      final newToken = 'sk-ant-oat01-${'b' * 48}';
      for (final text in [routineToken, newToken, routineLink]) {
        clipboard = text;
        await tapKey(tester, 'connect_claude_paste');
      }
      expect(backend.claudePastes, ['$newToken\n$routineId']);
    });
  });

  testWidgets('a routed question says where it went', (tester) async {
    ServerMessage message(String? status) => ServerMessage(
        'm', DateTime(2026), 'Book the flight', MessageSender.human, MessageType.text, null, false, [], [], [])
      ..routedToAgentName = 'OpenClaw'
      ..deliveryStatus = status;
    Future<void> pump(ServerMessage message) =>
        tester.pumpWidget(connectAgentHost(Scaffold(body: HumanMessage(message: message))));

    await pump(message('delivered'));
    expect(find.text('Sent to OpenClaw · Delivered'), findsOneWidget);
    await pump(message('pending'));
    expect(find.text('Sent to OpenClaw · Queued'), findsOneWidget);
    await pump(message(null));
    expect(find.text('Sent to OpenClaw'), findsOneWidget);
    await pump(message('delivered')..routedToAgentName = null);
    expect(find.byKey(const ValueKey('sent_to_agent')), findsNothing);
  });
}
