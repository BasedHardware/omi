import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/pages/chat/widgets/user_message.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/utils/app_channel.dart';

import '../../../helpers/render_shells.dart';
import 'connect_agent_fixture.dart';

/// Lead Agent controls on TestFlight, and their absence in the App Store build. With
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it also writes the PNGs used as PR evidence.
void main() {
  final used = DateTime.utc(2026, 10, 15);
  const toggle = ValueKey('lead_agent_toggle');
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

    const listening = {'mode': 'long_poll', 'ready': true, 'listening': true};
    const webhook = {'mode': 'webhook', 'ready': true, 'listening': false};
    const away = {'mode': 'long_poll', 'ready': true, 'listening': false};
    await expectStatus(listening, lead: true, text: 'Lead · Listening');
    await expectStatus(webhook, lead: true, text: 'Lead · Webhook');
    await expectStatus(away, lead: true, text: 'Lead · Queuing offline');
    await expectStatus(null, lead: true, text: 'Lead · Queuing offline');
    await expectStatus(webhook, lead: false, text: 'Voice ready · Webhook');
    await expectStatus(listening, lead: false, text: 'Voice ready');
    await expectStatus(null, lead: false, text: 'Connected');
  });

  testWidgets('one tap promotes an agent, and one tap demotes it', (tester) async {
    final backend = FakeAgentBackend(
      channel: AppChannel.beta,
      keys: {'OpenClaw': used, 'My Bot': used},
      voiceInbox: {
        for (final name in ['OpenClaw', 'My Bot']) name: {'mode': 'webhook', 'ready': true, 'listening': false},
      },
    );
    await pumpPage(tester, backend);
    await open(tester, 'custom_my bot');
    expect(find.byKey(copySetup), findsNothing, reason: 'voice is already set up');
    await tester.tap(find.byKey(toggle));
    await settle(tester);
    expect(backend.leadAgentWrites, ['key-My Bot']);
    await closeSheet(tester);
    expect(inRow('custom_my bot', 'Lead · Webhook'), findsOneWidget);
    expect(inRow('openClaw', 'Voice ready · Webhook'), findsOneWidget);
    expect(LeadAgentState.instance.isActive, isTrue);

    await open(tester, 'custom_my bot');
    await tester.tap(find.byKey(toggle));
    await settle(tester);
    expect(backend.leadAgentWrites, ['key-My Bot', null]);
    await closeSheet(tester);
    expect(inRow('custom_my bot', 'Voice ready · Webhook'), findsOneWidget);
    expect(LeadAgentState.instance.isActive, isFalse);
  });

  testWidgets('an agent without voice can lead, and its setup prompt is one tap away', (tester) async {
    final copied = captureClipboard(tester);
    final backend = FakeAgentBackend(channel: AppChannel.beta, keys: {'OpenClaw': used});
    await pumpPage(tester, backend);
    await open(tester, 'openClaw');
    await tester.tap(find.byKey(toggle));
    await settle(tester);
    expect(backend.leadAgentWrites, ['key-OpenClaw']);
    await tester.tap(find.byKey(copySetup));
    await settle(tester);
    expect(copied.single, contains('https://api.omi.me/v1/mcp/voice-inbox/guide'));
    expect(copied.single, startsWith('OpenClaw, '));
    expect(copied.single, contains('starting with `omi_mcp_ab`'));
    expect(backend.created, isEmpty, reason: 'it uses the key it already has');
  });

  testWidgets('a key made elsewhere that set up voice can be promoted, demoted and revoked', (tester) async {
    const row = 'manual_key-Grok bot hosted';
    final backend = FakeAgentBackend(
      channel: AppChannel.beta,
      keys: {'Grok Bot': used, 'Grok bot hosted': used, 'Dev script': used},
      manualKeys: {'Grok bot hosted', 'Dev script'},
      leadKeyId: 'key-Grok Bot',
      voiceInbox: {
        'Grok bot hosted': {'mode': 'webhook', 'ready': true, 'listening': true},
      },
    );
    await pumpPage(tester, backend);
    expect(inRow('grokBot', 'Lead · Queuing offline'), findsOneWidget);
    expect(inRow(row, 'Grok bot hosted'), findsOneWidget);
    expect(inRow(row, 'Voice ready · Webhook'), findsOneWidget);
    expect(find.text('Dev script'), findsNothing, reason: 'it never set up voice');

    await open(tester, row);
    expect(find.byKey(const ValueKey('agent_key_reconnect')), findsNothing, reason: 'it would make a second key');
    await tester.tap(find.byKey(toggle));
    await settle(tester);
    expect(backend.leadAgentWrites, ['key-Grok bot hosted']);
    await closeSheet(tester);
    expect(inRow(row, 'Lead · Webhook'), findsOneWidget);
    expect(inRow('grokBot', 'Connected'), findsOneWidget);

    await open(tester, row);
    await tester.tap(find.byKey(toggle));
    await settle(tester);
    expect(backend.leadAgentWrites, ['key-Grok bot hosted', null]);
    await tester.tap(find.byKey(const ValueKey('agent_key_revoke')));
    await settle(tester);
    await tester.tap(find.text('Revoke').last);
    await settle(tester);
    expect(backend.revokedKeys, ['key-Grok bot hosted']);
    expect(find.text('Grok bot hosted'), findsNothing);
    expect(backend.created, isEmpty);
  });

  testWidgets('a failed promotion says so and turns the switch back', (tester) async {
    final backend = FakeAgentBackend(channel: AppChannel.beta, keys: {'OpenClaw': used});
    await pumpPage(tester, backend);
    await open(tester, 'openClaw');
    backend.failLeadAgent = true;
    await tester.tap(find.byKey(toggle));
    await settle(tester);
    expect(find.text('Try Again'), findsOneWidget);
    expect(tester.widget<Switch>(find.byType(Switch)).value, isFalse);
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
      expect(find.byKey(toggle), findsNothing, reason: row);
      expect(find.text('Lead Agent'), findsNothing, reason: row);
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
    expect(find.byKey(toggle), findsNothing);
    expect(find.byKey(copySetup), findsNothing);
    expect(find.text('Lead Agent'), findsNothing);
    await tester.tap(find.byKey(const ValueKey('agent_key_reconnect')));
    await settle(tester);
    expect(find.textContaining('Connect yourself to my Omi account'), findsOneWidget);
    expect(find.textContaining('voice-inbox'), findsNothing);
    await closeSheet(tester);

    for (final row in ['hermes', 'custom_my bot']) {
      await open(tester, row);
      expect(find.byKey(toggle), findsOneWidget, reason: row);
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
    await open(tester, 'openClaw');
    expect(find.byKey(const ValueKey('agent_key_revoke')), findsOneWidget);
    expect(find.byKey(toggle), findsNothing);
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
