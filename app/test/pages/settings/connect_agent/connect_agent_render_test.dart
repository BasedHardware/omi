import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/pages/chat/widgets/user_message.dart';
import 'package:omi/pages/home/widgets/recap_notification_sheet.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/notifications/recap_notification_ask.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../../../helpers/daily_summary_fixtures.dart';
import '../../../helpers/render_shells.dart';
import '../../../support/test_browser.dart';
import 'connect_agent_fixture.dart';

/// Renders the agent screens in Integrations on an iPhone-sized screen, in light, dark and large text, and the
/// places that lead to them (Home's card, onboarding), and asserts each lays out without overflow. With
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it also writes the PNGs used as PR evidence.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
  });
  const iPhone = TargetPlatformVariant({TargetPlatform.iOS});
  final used = DateTime.now().subtract(const Duration(hours: 2));
  const webhook = {'mode': 'webhook', 'ready': true, 'listening': false};

  Future<void> shoot(WidgetTester tester, String name) => captureRenderFrame(tester, name);

  Future<void> tap(WidgetTester tester, String key) async {
    final target = find.byKey(ValueKey(key));
    await tester.ensureVisible(target);
    await settle(tester);
    await tester.tap(target);
    await settle(tester);
  }

  Future<void> pumpUnenrolledAgentHome(
    WidgetTester tester, {
    Brightness brightness = Brightness.dark,
    Set<AiTool>? tools,
  }) async {
    addTearDown(AnalyticsManager.resetForTesting);
    await AnalyticsManager().optOutTracking();
    await pumpHomeShell(tester, brightness: brightness, showAgentCard: true, agentCardTools: tools);
  }

  testWidgets('H1 Home agent card', (tester) async {
    await pumpUnenrolledAgentHome(tester);
    expect(find.byKey(const ValueKey('home_agent_card')), findsOneWidget);
    await shoot(tester, 'h1-home-agent-card');
  });

  testWidgets('H1L Home agent card, light, after answering Claude', (
    tester,
  ) async {
    await pumpUnenrolledAgentHome(
      tester,
      brightness: Brightness.light,
      tools: {AiTool.claude},
    );
    expect(find.byKey(const ValueKey('home_agent_card')), findsOneWidget);
    await shoot(tester, 'h1l-home-agent-card-light');
  });

  testWidgets('H3 Home agent card for an account with an Omi pendant, light', (tester) async {
    SharedPreferences.setMockInitialValues({'btDevice': jsonEncode(sampleRenderPendant.toJson())});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
    await pumpUnenrolledAgentHome(tester, brightness: Brightness.light);
    expect(find.text('Press your Omi, ask ChatGPT'), findsOneWidget);
    await shoot(tester, 'h3-home-agent-press-light');
  });

  testWidgets('H2 gear callout after dismissing the card, light', (
    tester,
  ) async {
    await pumpUnenrolledAgentHome(
      tester,
      brightness: Brightness.light,
    );
    await tester.drag(
      find.byKey(const ValueKey('home_agent_card')),
      const Offset(-500, 0),
    );
    await settle(tester);
    expect(find.byKey(const ValueKey('home_agent_card')), findsNothing);
    await shoot(tester, 'h2-gear-callout-light');
    await tester.tap(find.byKey(const ValueKey('settings_gear_hint_got_it')));
    await settle(tester);
  });

  testWidgets('O1 onboarding: agent notification examples', (tester) async {
    await pumpOnboardingShell(
      tester,
      AiToolsStep(goNext: () {}, random: math.Random(3)),
    );
    // Let three examples land so the stack shows cards behind the top one.
    for (var i = 0; i < 3; i++) {
      await tester.pump(agentExampleMaxGap);
    }
    await settle(tester);
    await shoot(tester, 'o1-onboarding-ai-tools');
  });

  testWidgets('O1L onboarding: agent notification examples, light', (
    tester,
  ) async {
    await pumpOnboardingShell(
      tester,
      AiToolsStep(goNext: () {}, random: math.Random(3)),
      brightness: Brightness.light,
    );
    for (var i = 0; i < 3; i++) {
      await tester.pump(agentExampleMaxGap);
    }
    await settle(tester);
    await shoot(tester, 'o1l-onboarding-ai-tools-light');
  });

  testWidgets('R1 recap notification ask, light', (tester) async {
    await pumpSheetOnShell(
      tester,
      (context) => showRecapNotificationSheet(
        context,
        check: RecapNotificationCheck(
          recap: sampleRecap(),
          status: OmiPermissionStatus.askable,
        ),
        track: (_, __) {},
        request: () async => true,
        openSettings: () async => true,
      ),
      brightness: Brightness.light,
    );
    await shoot(tester, 'r1-recap-notification-ask-light');
  });

  for (final (look, brightness, viewport, scale) in [
    ('light', Brightness.light, defaultRenderViewport, 1.0),
    ('dark', Brightness.dark, defaultRenderViewport, 1.0),
    ('large-text', Brightness.light, const Size(320, 568), 2.0),
  ]) {
    group(look, () {
      /// Integrations over [backend], with the phone's calendar connected.
      Future<FakeAgentBackend> pump(WidgetTester tester, FakeAgentBackend backend) async {
        tester.platformDispatcher.textScaleFactorTestValue = scale;
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        captureClipboard(tester);
        final browser = TestBrowser()..install();
        addTearDown(browser.dispose);
        await pumpRenderApp(
          tester,
          IntegrationsPage(service: backend.service()),
          brightness: brightness,
          viewport: viewport,
          includeDefaultProviders: false,
          settleFrames: 10,
          providers: [
            ChangeNotifierProvider<IntegrationProvider>(
              create: (_) => IntegrationProvider(
                fetchStatus: (key) async =>
                    IntegrationResponse(appKey: key, connected: key == IntegrationApp.deviceCalendar.key),
                persistPref: (_, __) async {},
                readCalendarPermission: () async => true,
              ),
            ),
          ],
        );
        return backend;
      }

      testWidgets('Integrations, before and after ChatGPT takes the button', (tester) async {
        final backend = await pump(tester, FakeAgentBackend());
        await shoot(tester, '1-integrations-$look');
        await tap(tester, 'connect_agent_chatgpt');
        await shoot(tester, '2-chatgpt-sheet-$look');
        await tap(tester, 'connect_chatgpt_open');
        backend.chatGptConnected = true;
        await tester.pump(const Duration(seconds: 5));
        await settle(tester);
        await shoot(tester, '3-chatgpt-sheet-signed-in-$look');
        backend.setUpHosted(HostedAgent.chatGpt);
        await tester.pump(const Duration(seconds: 5));
        await settle(tester);
        expect(find.text('Press once to talk to ChatGPT'), findsOneWidget);
        await shoot(tester, '4-integrations-chatgpt-answers-$look');
      }, variant: iPhone);

      testWidgets('More Agents', (tester) async {
        await pump(
          tester,
          FakeAgentBackend(
              chatGptConnected: true, keys: {'OpenClaw': used, 'Codex': null}, leadAgentId: 'key-OpenClaw'),
        );
        await tap(tester, 'more_agents');
        await shoot(tester, '5-more-agents-$look');
      }, variant: iPhone);

      testWidgets('Dot setup sheet', (tester) async {
        await pump(tester, FakeAgentBackend(chatGptConnected: true));
        await tap(tester, 'more_agents');
        await tap(tester, 'connect_agent_dot');
        await tap(tester, 'pendant_button_set_up');
        await shoot(tester, '5b-dot-sheet-$look');
      }, variant: iPhone);

      testWidgets('ChatGPT with the button', (tester) async {
        await pump(
          tester,
          FakeAgentBackend(
              chatGptConnected: true, readyHosted: {HostedAgent.chatGpt}, leadAgentId: HostedAgent.chatGpt.id),
        );
        await tap(tester, 'connect_agent_chatgpt');
        await shoot(tester, '6-chatgpt-page-$look');
      }, variant: iPhone);

      testWidgets('Claude, both stages', (tester) async {
        final backend = await pump(tester, FakeAgentBackend());
        await tap(tester, 'connect_agent_claude');
        await shoot(tester, '7-claude-sheet-$look');
        await tap(tester, 'connect_claude_open');
        backend.claudeConnected = true;
        await tester.pump(const Duration(seconds: 5));
        await settle(tester);
        await tap(tester, 'connect_claude_open_routine');
        await tap(tester, 'connect_claude_paste');
        expect(find.text("That isn't the token. Copy it in Claude, then paste it here."), findsOneWidget);
        await shoot(tester, '8-claude-sheet-routine-$look');
      }, variant: iPhone);

      testWidgets('Muse', (tester) async {
        await pump(tester, FakeAgentBackend());
        await tap(tester, 'connect_agent_muse');
        await shoot(tester, '9-muse-sheet-$look');
      }, variant: iPhone);

      testWidgets('a copied prompt, for any other agent', (tester) async {
        await pump(tester, FakeAgentBackend());
        await tap(tester, 'more_agents');
        await tap(tester, 'connect_agent_add');
        await tester.enterText(find.byKey(const ValueKey('add_agent_name')), 'T3');
        await settle(tester);
        await shoot(tester, '10-add-an-agent-$look');
        await tap(tester, 'add_agent_continue');
        await shoot(tester, '11-agent-prompt-$look');
        await tap(tester, 'agent_key_copy_prompt');
        await shoot(tester, '12-agent-prompt-copied-$look');
      }, variant: iPhone);

      testWidgets('an agent with the button, tested', (tester) async {
        await pump(
          tester,
          FakeAgentBackend(keys: {'OpenClaw': used}, leadAgentId: 'key-OpenClaw', voiceInbox: {'OpenClaw': webhook})
            ..leadAgentTest = () async => const LeadAgentTestResult(ok: true, mode: 'webhook', latencyMs: 143),
        );
        await tap(tester, 'connect_agent_openClaw');
        await tap(tester, 'pendant_button_test');
        expect(find.text('Delivered in 143 ms'), findsOneWidget);
        await shoot(tester, '13-agent-page-$look');
      }, variant: iPhone);

      testWidgets('an agent that needs its voice setup', (tester) async {
        await pump(tester, FakeAgentBackend(keys: {'OpenClaw': used}));
        await tap(tester, 'connect_agent_openClaw');
        await tap(tester, 'pendant_button_set_up');
        await shoot(tester, '14-voice-setup-sheet-$look');
      }, variant: iPhone);

      testWidgets('ChatGPT approved with too little access', (tester) async {
        await pump(tester, FakeAgentBackend(chatGptConnected: true, chatGptScopes: ['memories.read']));
        await shoot(tester, '15-integrations-reconnect-$look');
        await tap(tester, 'connect_agent_chatgpt');
        await shoot(tester, '16-chatgpt-sheet-reconnect-$look');
      }, variant: iPhone);

      testWidgets('a routed question in chat', (tester) async {
        tester.platformDispatcher.textScaleFactorTestValue = scale;
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        final question = ServerMessage('m', DateTime(2026), 'Book the 9 am flight to Denver', MessageSender.human,
            MessageType.text, null, false, [], [], [])
          ..routedToAgentName = 'OpenClaw'
          ..deliveryStatus = 'delivered';
        await pumpRenderApp(
          tester,
          Scaffold(
            body: SafeArea(child: Padding(padding: const EdgeInsets.all(16), child: HumanMessage(message: question))),
          ),
          brightness: brightness,
          viewport: viewport,
          includeDefaultProviders: false,
        );
        await shoot(tester, '17-chat-label-$look');
      });
    });
  }
}
