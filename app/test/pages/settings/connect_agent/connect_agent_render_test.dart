import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/home/widgets/recap_notification_sheet.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/notifications/recap_notification_ask.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../../../helpers/daily_summary_fixtures.dart';
import '../../../helpers/render_shells.dart';
import 'connect_agent_fixture.dart';

/// Renders every Connect an Agent state on an iPhone-sized screen inside realistic app shells
/// (populated Home feed, real onboarding backdrop, and sheet over Home) and asserts each lays out
/// without overflow. With `--dart-define=OMI_RENDER_OUTPUT=<dir>` (or legacy
/// `CONNECT_AGENT_RENDER_OUTPUT=<dir>`) it also writes the PNGs used as PR evidence.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
  });
  const legacyOutput = String.fromEnvironment('CONNECT_AGENT_RENDER_OUTPUT');

  Future<void> shoot(WidgetTester tester, String name) => captureRenderFrame(tester, name, outputDir: legacyOutput);

  Future<void> pumpUnenrolledAgentHome(
    WidgetTester tester, {
    Brightness brightness = Brightness.dark,
    Set<AiTool>? tools,
  }) async {
    addTearDown(AnalyticsManager.resetForTesting);
    await AnalyticsManager().optOutTracking();
    await pumpHomeShell(tester, brightness: brightness, showAgentCard: true, agentCardTools: tools);
  }

  Future<FakeAgentBackend> pump(
    WidgetTester tester,
    FakeAgentBackend backend, {
    Brightness brightness = Brightness.dark,
  }) async {
    await pumpRenderApp(
      tester,
      ConnectAgentPage(service: backend.service()),
      brightness: brightness,
      includeDefaultProviders: false,
    );
    return backend;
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

  testWidgets('P3L Claude sheet, light', (tester) async {
    await pump(tester, FakeAgentBackend(), brightness: Brightness.light);
    await tester.tap(find.byKey(const ValueKey('connect_agent_claude')));
    await settle(tester);
    await shoot(tester, 'p3l-claude-connect-sheet-light');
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

  testWidgets('P3 Claude sheet', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_claude')));
    await settle(tester);
    await shoot(tester, 'p3-claude-connect-sheet');
  });

  testWidgets('1 hub', (tester) async {
    await pump(
      tester,
      FakeAgentBackend(
        chatGptConnected: true,
        museConnected: true,
        keys: {'Instinct': DateTime.now().subtract(const Duration(hours: 2))},
      ),
    );
    await shoot(tester, '1-connect-an-agent');
  });

  testWidgets('1b hub scrolled to other agents', (tester) async {
    await pump(
      tester,
      FakeAgentBackend(
        keys: {
          'Codex': DateTime.now().subtract(const Duration(hours: 5)),
          'My Assistant': null,
        },
      ),
    );
    await tester.drag(find.byType(ListView), const Offset(0, -600));
    await settle(tester);
    expect(find.text('Codex'), findsOneWidget);
    await shoot(tester, '1b-connect-an-agent-other-agents');
  });

  testWidgets('9 add an agent', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.drag(find.byType(ListView), const Offset(0, -600));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_agent_add')));
    await settle(tester);
    await tester.enterText(
      find.byKey(const ValueKey('add_agent_name')),
      'Codex',
    );
    await settle(tester);
    await shoot(tester, '9-add-an-agent');
  });

  testWidgets('10 Muse sign-in sheet', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_muse')));
    await settle(tester);
    await shoot(tester, '10-muse-sign-in-sheet');
  });

  for (final brightness in Brightness.values) {
    testWidgets('10b Muse connected, ${brightness.name}', (tester) async {
      await pump(tester, FakeAgentBackend(museConnected: true), brightness: brightness);
      await tester.tap(find.byKey(const ValueKey('connect_agent_muse')));
      await settle(tester);
      await shoot(tester, '10b-muse-connected-${brightness.name}');
      await tester.tap(find.byKey(const ValueKey('connect_muse_show_setup')));
      await settle(tester);
      await shoot(tester, '10c-muse-connected-setup-${brightness.name}');
    });
  }

  testWidgets('2 ChatGPT one-tap sheet', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_chatgpt')));
    await settle(tester);
    await shoot(tester, '2-chatgpt-connect-sheet');
  });

  testWidgets('3 ChatGPT connected', (tester) async {
    await pump(tester, FakeAgentBackend(chatGptConnected: true));
    await tester.tap(find.byKey(const ValueKey('connect_agent_chatgpt')));
    await settle(tester);
    await shoot(tester, '3-chatgpt-connected');
  });

  testWidgets('3b partial ChatGPT grant: reconnect sheet offers Disconnect', (
    tester,
  ) async {
    await pump(
      tester,
      FakeAgentBackend(
        chatGptConnected: true,
        chatGptScopes: ['memories.read'],
      ),
    );
    await tester.tap(find.text('Reconnect'));
    await settle(tester);
    expect(
      find.byKey(const ValueKey('connect_chatgpt_disconnect')),
      findsOneWidget,
    );
    await shoot(tester, '3b-chatgpt-reconnect-sheet-disconnect');
  });

  testWidgets('4 agent prompt before copy', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.scrollUntilVisible(
      find.byKey(const ValueKey('connect_agent_instinct')),
      200,
    );
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await shoot(tester, '4-agent-prompt');
  });

  testWidgets('5 agent prompt after copy', (tester) async {
    captureClipboard(tester);
    await pump(tester, FakeAgentBackend());
    await tester.scrollUntilVisible(
      find.byKey(const ValueKey('connect_agent_instinct')),
      200,
    );
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await settle(tester);
    await shoot(tester, '5-agent-prompt-copied');
  });

  testWidgets('6 active agent', (tester) async {
    await pump(
      tester,
      FakeAgentBackend(
        keys: {'Instinct': DateTime.now().subtract(const Duration(hours: 2))},
      ),
    );
    await tester.scrollUntilVisible(
      find.byKey(const ValueKey('connect_agent_instinct')),
      200,
    );
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await shoot(tester, '6-active-agent');
  });
}
