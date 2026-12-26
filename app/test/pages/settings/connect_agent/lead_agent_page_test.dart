import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/pages/chat/widgets/user_message.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/app_channel.dart';

import '../../../helpers/render_shells.dart';
import 'connect_agent_fixture.dart';

/// The Pendant Button card and voice setup on TestFlight, and their absence in the App Store build. With
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it also writes the PNGs used as PR evidence.
void main() {
  final used = DateTime.utc(2026, 10, 15);
  const destination = ValueKey('pendant_button_destination');
  const test = ValueKey('pendant_button_test');
  const webhook = {'mode': 'webhook', 'ready': true, 'listening': false};
  const listening = {'mode': 'long_poll', 'ready': true, 'listening': true};
  const away = {'mode': 'long_poll', 'ready': true, 'listening': false};
  const copySetup = ValueKey('lead_agent_copy_setup');

  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'u1'});
    await SharedPreferencesUtil.init();
    LeadAgentState.instance = LeadAgentState(channel: () => AppChannel.beta, load: () async => null);
    addTearDown(() => LeadAgentState.instance = LeadAgentState());
  });

  Future<void> pumpPage(WidgetTester tester, FakeAgentBackend backend) async {
    useTallViewport(tester);
    await tester.pumpWidget(connectAgentHost(ConnectAgentPage(service: backend.service())));
    await settle(tester);
  }

  Future<void> open(WidgetTester tester, String row) async {
    await tester.tap(find.byKey(ValueKey('connect_agent_$row')));
    await settle(tester);
  }

  Future<void> closeSheet(WidgetTester tester) async {
    await tester.tapAt(const Offset(195, 10)); // the scrim
    await settle(tester);
  }

  Finder inRow(String row, String text) =>
      find.descendant(of: find.byKey(ValueKey('connect_agent_$row')), matching: find.text(text));

  testWidgets('each connected agent shows how it takes voice', (tester) async {
    Future<void> expectStatus(Map<String, dynamic>? inbox, {required bool lead, required String text}) async {
      await tester.pumpWidget(const SizedBox());
      await pumpPage(
        tester,
        FakeAgentBackend(
          channel: AppChannel.beta,
          keys: {'OpenClaw': used},
          leadKeyId: lead ? 'key-OpenClaw' : null,
          voiceInbox: {if (inbox != null) 'OpenClaw': inbox},
        ),
      );
      expect(inRow('openClaw', text), findsOneWidget, reason: '$inbox lead=$lead');
    }

    await expectStatus(listening, lead: true, text: 'Lead · Listening');
    await expectStatus(webhook, lead: true, text: 'Lead · Webhook');
    await expectStatus(away, lead: true, text: 'Lead · Queuing offline');
    await expectStatus(null, lead: true, text: 'Needs voice setup');
    await expectStatus(webhook, lead: false, text: 'Voice ready · Webhook');
    await expectStatus(listening, lead: false, text: 'Voice ready');
    await expectStatus(null, lead: false, text: 'Connected');
  });

  Finder pick(String id) => find.byKey(ValueKey('pendant_button_pick_$id'));

  Finder within(Finder row, String text) => find.descendant(of: row, matching: find.text(text));

  Future<void> tap(WidgetTester tester, Finder finder) async {
    await tester.tap(finder);
    await settle(tester);
  }

  testWidgets('the card says who answers the pendant button and how', (tester) async {
    Future<void> expectCard(Map<String, dynamic>? inbox, String status, Color color) async {
      await tester.pumpWidget(const SizedBox());
      await pumpPage(
        tester,
        FakeAgentBackend(
          channel: AppChannel.beta,
          keys: {'Grok hosted': used},
          manualKeys: {'Grok hosted'},
          leadKeyId: 'key-Grok hosted',
          voiceInbox: {if (inbox != null) 'Grok hosted': inbox},
        ),
      );
      final card = find.byKey(destination);
      expect(within(card, 'Grok hosted'), findsOneWidget);
      expect(within(card, status), findsOneWidget);
      final dot = tester.widget<OmiStatusDot>(find.descendant(of: card, matching: find.byType(OmiStatusDot)));
      expect(dot.color, color, reason: status);
      expect(find.byKey(test), findsNothing, reason: 'the test lives in the picker');
    }

    await expectCard(webhook, 'Live · Webhook', OmiPalette.dark.success);
    await expectCard(listening, 'Live · Listening', OmiPalette.dark.success);
    await expectCard(away, 'Ready · Queuing offline', OmiPalette.dark.textTertiary);
    await expectCard(null, 'Needs voice setup', OmiPalette.dark.warning);

    await tester.pumpWidget(const SizedBox());
    await pumpPage(tester, FakeAgentBackend(channel: AppChannel.beta, keys: {'OpenClaw': used}));
    expect(within(find.byKey(destination), 'Omi (Default)'), findsOneWidget);
    expect(within(find.byKey(destination), 'Answers your pendant button'), findsOneWidget);
    expect(find.byKey(test), findsNothing);
    expect(tester.getTopLeft(find.byKey(destination)).dy,
        lessThan(tester.getTopLeft(find.byKey(const ValueKey('connect_agent_chatgpt'))).dy));
  });

  testWidgets('the picker offers Omi and voice-ready agents, and one tap switches', (tester) async {
    final backend = FakeAgentBackend(
      channel: AppChannel.beta,
      keys: {
        'OpenClaw': used,
        'Hermes': used.add(const Duration(days: 1)),
        'Web bot': used.add(const Duration(days: 2)),
        'Codex': used,
        'Instinct': used,
      },
      manualKeys: {'Web bot'},
      voiceInbox: {'OpenClaw': webhook, 'Hermes': listening, 'Web bot': away, 'Instinct': webhook},
    );
    await pumpPage(tester, backend);
    await tap(tester, find.byKey(destination));
    final order = ['omi', 'key-Web bot', 'key-Hermes', 'key-OpenClaw'];
    final tops = [for (final id in order) tester.getTopLeft(pick(id)).dy];
    expect(tops, [...tops]..sort(), reason: 'most recently active first, after Omi');
    expect(pick('key-Codex'), findsNothing);
    expect(pick('key-Instinct'), findsNothing);
    expect(within(pick('key-Web bot'), 'Voice ready'), findsOneWidget);
    expect(within(pick('key-Hermes'), 'Live · Listening'), findsOneWidget);
    expect(within(pick('key-OpenClaw'), 'Live · Webhook'), findsOneWidget);
    expect(find.descendant(of: pick('omi'), matching: find.byIcon(Icons.check)), findsOneWidget);
    expect(find.byKey(test), findsNothing, reason: 'Omi needs no test');

    await tap(tester, pick('key-OpenClaw'));
    expect(backend.leadAgentWrites, ['key-OpenClaw']);
    expect(pick('omi'), findsNothing, reason: 'the sheet closed');
    expect(within(find.byKey(destination), 'OpenClaw'), findsOneWidget);
    expect(inRow('openClaw', 'Lead · Webhook'), findsOneWidget);
    expect(LeadAgentState.instance.isActive, isTrue);

    await tap(tester, find.byKey(destination));
    expect(tester.getTopLeft(find.byKey(test)).dy, tester.getBottomLeft(pick('key-OpenClaw')).dy,
        reason: 'the test sits right under the chosen agent');
    expect(tester.getTopLeft(find.byKey(test)).dx, greaterThan(tester.getTopLeft(pick('key-OpenClaw')).dx));
    await tap(tester, pick('key-OpenClaw'));
    expect(backend.leadAgentWrites, ['key-OpenClaw'], reason: 'it was already chosen');
    await tap(tester, find.byKey(destination));
    await tap(tester, pick('omi'));
    expect(backend.leadAgentWrites, ['key-OpenClaw', null]);
    expect(within(find.byKey(destination), 'Omi (Default)'), findsOneWidget);
    expect(LeadAgentState.instance.isActive, isFalse);
  });

  testWidgets('a chosen agent without voice is shown as such and can be switched away from', (tester) async {
    final backend = FakeAgentBackend(
      channel: AppChannel.beta,
      keys: {'Grok Bot': used, 'Grok bot': used, 'Script': used},
      manualKeys: {'Grok bot', 'Script'},
      leadKeyId: 'key-Script',
      voiceInbox: {'Grok Bot': webhook, 'Grok bot': webhook},
    );
    await pumpPage(tester, backend);
    await tap(tester, find.byKey(destination));
    expect(within(pick('key-Script'), 'Needs voice setup'), findsOneWidget);
    expect(find.descendant(of: pick('key-Script'), matching: find.byIcon(Icons.check)), findsOneWidget);
    // Two agents that read the same are told apart by their keys.
    expect(within(pick('key-Grok Bot'), 'Live · Webhook · omi_mcp_ab'), findsOneWidget);
    await tap(tester, pick('key-Grok bot'));
    expect(backend.leadAgentWrites, ['key-Grok bot']);
    await tap(tester, find.byKey(destination));
    expect(pick('key-Script'), findsNothing, reason: 'it cannot be chosen again');
  });

  testWidgets('setting up another agent points at the list', (tester) async {
    await pumpPage(tester, FakeAgentBackend(channel: AppChannel.beta, keys: {'OpenClaw': used}));
    await tap(tester, find.byKey(destination));
    await tap(tester, find.byKey(const ValueKey('pendant_button_set_up')));
    expect(find.textContaining('copy its voice setup prompt'), findsOneWidget);
    expect(pick('omi'), findsNothing);
  });

  testWidgets('a refused choice says so and puts the old one back', (tester) async {
    final backend =
        FakeAgentBackend(channel: AppChannel.beta, keys: {'OpenClaw': used}, voiceInbox: {'OpenClaw': webhook});
    await pumpPage(tester, backend);
    await tap(tester, find.byKey(destination));
    backend.failLeadAgent = true;
    await tap(tester, pick('key-OpenClaw'));
    expect(within(find.byKey(destination), 'Omi (Default)'), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);
    backend.failLeadAgent = false;
    await tap(tester, find.text('Try Again'));
    expect(backend.leadAgentWrites, ['key-OpenClaw']);
    expect(within(find.byKey(destination), 'OpenClaw'), findsOneWidget);
  });

  testWidgets('Send Test says what happened', (tester) async {
    final backend = FakeAgentBackend(
      channel: AppChannel.beta,
      keys: {'OpenClaw': used},
      leadKeyId: 'key-OpenClaw',
      voiceInbox: {'OpenClaw': webhook},
    );
    await pumpPage(tester, backend);
    await tap(tester, find.byKey(destination));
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
    expect(pick('key-OpenClaw'), findsOneWidget, reason: 'the sheet stayed open');
    expect(backend.leadAgentWrites, isEmpty);
  });

  testWidgets('a test in flight shows progress, and its result never lands on another agent', (tester) async {
    final answer = Completer<LeadAgentTestResult>();
    final backend = FakeAgentBackend(
      channel: AppChannel.beta,
      keys: {'OpenClaw': used, 'Hermes': used},
      leadKeyId: 'key-OpenClaw',
      voiceInbox: {'OpenClaw': webhook, 'Hermes': webhook},
    )..leadAgentTest = () => answer.future;
    const delivered = LeadAgentTestResult(ok: true, mode: 'webhook', latencyMs: 143);
    await pumpPage(tester, backend);
    await tap(tester, find.byKey(destination));
    await tap(tester, find.byKey(test));
    expect(find.descendant(of: find.byKey(test), matching: find.byType(OmiSpinner)), findsOneWidget);
    await tester.tap(find.byKey(test), warnIfMissed: false);
    expect(backend.leadAgentTests, 1, reason: 'one at a time');
    await tap(tester, pick('key-Hermes'));
    await tap(tester, find.byKey(destination));
    answer.complete(delivered);
    await settle(tester);
    expect(find.byKey(test), findsOneWidget);
    expect(find.textContaining('Delivered'), findsNothing);

    backend.leadAgentTest = () async => delivered;
    await tap(tester, find.byKey(test));
    expect(find.text('Delivered in 143 ms'), findsOneWidget);
    await tap(tester, pick('key-OpenClaw'));
    await tap(tester, find.byKey(destination));
    expect(find.byKey(test), findsOneWidget);
    expect(find.textContaining('Delivered'), findsNothing, reason: 'that was the other agent');
  });

  testWidgets("an agent's sheet has no switch, only the voice setup prompt it still needs", (tester) async {
    final copied = captureClipboard(tester);
    final backend = FakeAgentBackend(
      channel: AppChannel.beta,
      keys: {'OpenClaw': used, 'Hermes': used, 'Codex': null},
      voiceInbox: {'Hermes': webhook},
    );
    await pumpPage(tester, backend);
    await open(tester, 'hermes');
    expect(find.byKey(copySetup), findsNothing, reason: 'voice is already set up');
    expect(find.byKey(const ValueKey('agent_key_revoke')), findsOneWidget);
    await closeSheet(tester);
    await open(tester, 'custom_codex');
    expect(find.byKey(copySetup), findsNothing, reason: 'it has not connected yet');
    await closeSheet(tester);
    await open(tester, 'openClaw');
    expect(find.byType(OmiSwitch), findsNothing);
    await tap(tester, find.byKey(copySetup));
    expect(copied.single, contains('https://api.omi.me/v1/mcp/voice-inbox/guide'));
    expect(copied.single, startsWith('OpenClaw, '));
    expect(copied.single, contains('starting with `omi_mcp_ab`'));
    expect(backend.created, isEmpty, reason: 'it uses the key it already has');
    expect(backend.leadAgentWrites, isEmpty);
  });

  testWidgets('a key made elsewhere that set up voice is listed and can be revoked', (tester) async {
    const row = 'manual_key-Grok bot hosted';
    final backend = FakeAgentBackend(
      channel: AppChannel.beta,
      keys: {'Grok Bot': used, 'Grok bot hosted': used, 'Dev script': used},
      manualKeys: {'Grok bot hosted', 'Dev script'},
      leadKeyId: 'key-Grok bot hosted',
      voiceInbox: {'Grok bot hosted': webhook},
    );
    await pumpPage(tester, backend);
    expect(inRow(row, 'Lead · Webhook'), findsOneWidget);
    expect(inRow('grokBot', 'Connected'), findsOneWidget);
    expect(find.text('Dev script'), findsNothing, reason: 'it never set up voice');
    await open(tester, row);
    expect(find.byKey(const ValueKey('agent_key_reconnect')), findsNothing, reason: 'it would make a second key');
    await tap(tester, find.byKey(const ValueKey('agent_key_revoke')));
    await tap(tester, find.text('Revoke').last);
    expect(backend.revokedKeys, ['key-Grok bot hosted']);
    expect(find.text('Grok bot hosted'), findsNothing);
    expect(within(find.byKey(destination), 'Omi (Default)'), findsOneWidget);
  });

  testWidgets('ChatGPT, Claude and Muse never offer it, nor does an agent still waiting to connect', (tester) async {
    await pumpPage(
      tester,
      FakeAgentBackend(
        channel: AppChannel.beta,
        chatGptConnected: true,
        claudeConnected: true,
        museConnected: true,
        keys: {'Instinct': null},
      ),
    );
    for (final row in ['claude', 'muse', 'instinct', 'chatgpt']) {
      if (row != 'instinct') expect(inRow(row, 'Connected'), findsOneWidget);
      await open(tester, row);
      expect(find.byKey(copySetup), findsNothing, reason: row);
      if (row != 'chatgpt') await closeSheet(tester);
    }
  });

  testWidgets('Instinct cannot listen, so its row, sheet and prompt never mention voice', (tester) async {
    final backend = FakeAgentBackend(
      channel: AppChannel.beta,
      keys: {'Instinct': used, 'Hermes': used, 'My Bot': used},
      leadKeyId: 'key-Instinct',
      voiceInbox: {
        for (final name in ['Instinct', 'Hermes', 'My Bot'])
          name: {'mode': 'long_poll', 'ready': true, 'listening': true},
      },
    );
    await pumpPage(tester, backend);
    expect(
      find.descendant(
          of: find.byKey(const ValueKey('connect_agent_instinct')), matching: find.textContaining('Last used')),
      findsOneWidget,
    );
    expect(find.textContaining('Lead ·'), findsNothing);
    expect(inRow('hermes', 'Voice ready'), findsOneWidget);

    await open(tester, 'instinct');
    expect(find.text('Instinct Is Connected'), findsOneWidget);
    expect(find.byKey(copySetup), findsNothing);
    await tester.tap(find.byKey(const ValueKey('agent_key_reconnect')));
    await settle(tester);
    expect(find.textContaining('Connect yourself to my Omi account'), findsOneWidget);
    expect(find.textContaining('voice-inbox'), findsNothing);
    await closeSheet(tester);

    for (final row in ['hermes', 'custom_my bot']) {
      await open(tester, row);
      await tester.tap(find.byKey(const ValueKey('agent_key_reconnect')));
      await settle(tester);
      expect(find.textContaining('voice-inbox'), findsOneWidget, reason: row);
      await closeSheet(tester);
    }
  });

  testWidgets('the App Store build shows none of it', (tester) async {
    final backend = FakeAgentBackend(
      keys: {'OpenClaw': used, 'Grok bot hosted': used},
      manualKeys: {'Grok bot hosted'},
      leadKeyId: 'key-OpenClaw',
      voiceInbox: {
        for (final name in ['OpenClaw', 'Grok bot hosted'])
          name: {'mode': 'webhook', 'ready': true, 'listening': false},
      },
    );
    await pumpPage(tester, backend);
    expect(find.text('Grok bot hosted'), findsNothing);
    expect(find.textContaining('Last used'), findsOneWidget);
    expect(find.textContaining('Lead'), findsNothing);
    expect(find.byKey(destination), findsNothing);
    expect(find.text('Pendant Button'), findsNothing);
    await open(tester, 'openClaw');
    expect(find.byKey(const ValueKey('agent_key_revoke')), findsOneWidget);
    expect(find.byKey(copySetup), findsNothing);
    expect(backend.leadAgentReads, 0);
  });

  testWidgets('a routed question says where it went, on TestFlight only', (tester) async {
    ServerMessage message(String? status) => ServerMessage(
        'm', DateTime(2026), 'Book the flight', MessageSender.human, MessageType.text, null, false, [], [], [])
      ..routedToAgentName = 'OpenClaw'
      ..deliveryStatus = status;
    Future<void> pump(ServerMessage message, AppChannel channel) =>
        tester.pumpWidget(connectAgentHost(Scaffold(body: HumanMessage(message: message, channel: () => channel))));

    await pump(message('delivered'), AppChannel.beta);
    expect(find.text('Sent to OpenClaw · Delivered'), findsOneWidget);
    await pump(message('pending'), AppChannel.beta);
    expect(find.text('Sent to OpenClaw · Queued'), findsOneWidget);
    await pump(message(null), AppChannel.beta);
    expect(find.text('Sent to OpenClaw'), findsOneWidget);
    await pump(message('delivered'), AppChannel.store);
    expect(find.textContaining('OpenClaw'), findsNothing);
    await pump(message('delivered')..routedToAgentName = null, AppChannel.beta);
    expect(find.byKey(const ValueKey('sent_to_agent')), findsNothing);
  });

  for (final brightness in Brightness.values) {
    testWidgets('the Pendant Button card and picker render in ${brightness.name}', (tester) async {
      final backend = FakeAgentBackend(
        channel: AppChannel.beta,
        chatGptConnected: true,
        museConnected: true,
        keys: {'Hermes': used.add(const Duration(days: 1)), 'OpenClaw': used, 'Grok bot hosted': used},
        manualKeys: {'Grok bot hosted'},
        leadKeyId: 'key-Hermes',
        voiceInbox: {'Hermes': webhook, 'OpenClaw': listening, 'Grok bot hosted': away},
      )..leadAgentTest = () async => const LeadAgentTestResult(ok: true, mode: 'webhook', latencyMs: 143);
      await pumpRenderApp(tester, ConnectAgentPage(service: backend.service()),
          brightness: brightness, includeDefaultProviders: false);
      await settle(tester);
      expect(find.byKey(test), findsNothing);
      await captureRenderFrame(tester, 'pendant-button-card-${brightness.name}');
      await tap(tester, find.byKey(destination));
      await tap(tester, find.byKey(test));
      expect(find.text('Delivered in 143 ms'), findsOneWidget);
      await captureRenderFrame(tester, 'pendant-button-picker-${brightness.name}');
    });

    testWidgets('renders in ${brightness.name}', (tester) async {
      final backend = FakeAgentBackend(
        channel: AppChannel.beta,
        chatGptConnected: true,
        keys: {'OpenClaw': used, 'Hermes': used},
        leadKeyId: 'key-OpenClaw',
        voiceInbox: {
          'OpenClaw': {'mode': 'long_poll', 'ready': true, 'listening': true}
        },
      );
      await pumpRenderApp(tester, ConnectAgentPage(service: backend.service()),
          brightness: brightness, includeDefaultProviders: false);
      await settle(tester);
      await tester.scrollUntilVisible(find.byKey(const ValueKey('connect_agent_openClaw')), 200);
      await settle(tester);
      await captureRenderFrame(tester, 'lead-agent-list-${brightness.name}');
      await open(tester, 'hermes');
      await captureRenderFrame(tester, 'lead-agent-sheet-${brightness.name}');
    });

    testWidgets('a voice key made elsewhere renders in ${brightness.name}', (tester) async {
      final backend = FakeAgentBackend(
        channel: AppChannel.beta,
        keys: {'Grok Bot': used, 'Grok bot hosted': used},
        manualKeys: {'Grok bot hosted'},
        voiceInbox: {
          'Grok bot hosted': {'mode': 'webhook', 'ready': true, 'listening': true},
        },
      );
      await pumpRenderApp(tester, ConnectAgentPage(service: backend.service()),
          brightness: brightness, includeDefaultProviders: false);
      await settle(tester);
      await tester.drag(find.byType(ListView), const Offset(0, -600));
      await settle(tester);
      expect(find.text('Voice ready · Webhook'), findsOneWidget);
      await captureRenderFrame(tester, 'lead-agent-manual-key-${brightness.name}');
      await open(tester, 'manual_key-Grok bot hosted');
      await captureRenderFrame(tester, 'lead-agent-manual-key-sheet-${brightness.name}');
    });

    testWidgets('connected Instinct renders in ${brightness.name}', (tester) async {
      final backend = FakeAgentBackend(channel: AppChannel.beta, keys: {'Instinct': used});
      await pumpRenderApp(tester, ConnectAgentPage(service: backend.service()),
          brightness: brightness, includeDefaultProviders: false);
      await settle(tester);
      await tester.scrollUntilVisible(find.byKey(const ValueKey('connect_agent_instinct')), 200);
      await settle(tester);
      await open(tester, 'instinct');
      await captureRenderFrame(tester, 'lead-agent-instinct-sheet-${brightness.name}');
    });

    testWidgets('chat label renders in ${brightness.name}', (tester) async {
      final question = ServerMessage('m', DateTime(2026), 'Book the 9 am flight to Denver', MessageSender.human,
          MessageType.text, null, false, [], [], [])
        ..routedToAgentName = 'OpenClaw'
        ..deliveryStatus = 'delivered';
      await pumpRenderApp(
        tester,
        Scaffold(
          body: SafeArea(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: HumanMessage(message: question, channel: () => AppChannel.beta),
            ),
          ),
        ),
        brightness: brightness,
        includeDefaultProviders: false,
      );
      await captureRenderFrame(tester, 'lead-agent-chat-${brightness.name}');
    });
  }
}
