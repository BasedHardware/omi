// What chat says about a connected agent: the chip in the composer and the offer under an answer.
// Images: --dart-define=OMI_RENDER_OUTPUT=<dir>.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/pages/chat/widgets/chat_agent_offer.dart';
import 'package:omi/pages/chat/widgets/chat_composer_parts.dart';
import 'package:omi/pages/chat/widgets/user_message.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/services/agent_connect/pendant_press.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/render_shells.dart';
import '../settings/connect_agent/connect_agent_fixture.dart';

const _connectChip = ValueKey('chat_connect_ai_chip');
const _pressChip = ValueKey('chat_agent_button_chip');
const _buttonChip = ValueKey('chat_pendant_button_chip');
const _appChip = ValueKey('chat_app_chip');
const _offerTitle = 'Ask about your day in ChatGPT or Claude';

ServerMessage _message(String id, String text, {bool mine = false, Map<String, Object?> more = const {}}) =>
    ServerMessage.fromJson({
      'id': id,
      'created_at': '2026-12-29T12:00:00Z',
      'text': text,
      'sender': mine ? 'human' : 'ai',
      'type': 'text',
      ...more,
    });

/// Answers every message without a server; [more] is added to each answer.
class _Chat extends MessageProvider {
  _Chat({List<ServerMessage> shown = const [], Map<String, Object?> more = const {}}) {
    messages = [...shown];
    replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
      final id = 'r${++_answers}';
      yield ServerMessageChunk(id, '', MessageChunkType.done,
          message: _message(id, 'You met Anna and agreed on the new date.', more: more));
    };
  }

  int _answers = 0;

  @override
  Future<void> fetchChatApps() async {}

  @override
  Future refreshMessages({bool dropdownSelected = false}) async {}
}

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    PlatformManager.initializeForLocalHarness();
    Env.overrideApiBaseUrl('http://127.0.0.1:9/');
    SharedPreferences.setMockInitialValues({'uid': 'u1'});
    await SharedPreferencesUtil.init();
  });
  tearDown(() {
    Env.clearApiBaseUrlOverrideForTesting();
    AgentCardGate.resetInstance();
  });

  Future<void> pumpChat(
    WidgetTester tester,
    _Chat chat, {
    Future<bool> Function()? connected,
    AppProvider? apps,
    Brightness brightness = Brightness.light,
    Size viewport = defaultRenderViewport,
  }) async {
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: connected ?? () async => false));
    await pumpRenderApp(
      tester,
      const ChatPage(),
      brightness: brightness,
      fresh: brightness == Brightness.light,
      viewport: viewport,
      providers: [
        ChangeNotifierProvider<MessageProvider>(create: (_) => chat),
        ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
        ChangeNotifierProvider(create: (_) => HomeProvider()),
        ChangeNotifierProvider(create: (_) => VoiceRecorderProvider()),
        ChangeNotifierProvider<AppProvider>(create: (_) => apps ?? AppProvider()),
        ChangeNotifierProvider<IntegrationProvider>(create: (_) => unconnectedApps()),
      ],
      settleFrames: 20,
    );
  }

  Future<void> pairPendant() async {
    await SharedPreferencesUtil().btDeviceSet(sampleRenderPendant);
  }

  Future<void> ask(WidgetTester tester, String text) async {
    await tester.enterText(find.byKey(const ValueKey('omi.chat.input')), text);
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('omi.chat.send')));
    await settleRenderFrames(tester, frames: 12);
  }

  Future<void> close(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 5));
  }

  Finder text(String value) => find.text(value);

  for (final brightness in Brightness.values) {
    testWidgets('nothing connected: the chip connects, and the answer carries an offer, ${brightness.name}',
        (tester) async {
      await pumpChat(tester, _Chat(shown: [_message('m0', 'Hi! Ask me about your day.')]), brightness: brightness);
      expect(text('Connect Your AI'), findsOneWidget);
      expect(find.byKey(_appChip), findsNothing);
      expect(find.byType(ChatAgentOffer), findsNothing, reason: 'only under an answer that came here');
      await captureRenderFrame(tester, 'chat-connect-chip-${brightness.name}');

      await ask(tester, 'What did I agree with Anna?');
      expect(text(_offerTitle), findsOneWidget);
      await captureRenderFrame(tester, 'chat-agent-offer-${brightness.name}');

      await ask(tester, 'And when?');
      expect(find.byType(ChatAgentOffer), findsNothing, reason: 'once a day');
      await close(tester);
    });
  }

  testWidgets('the offer opens Integrations from chat, and its X takes it away for two weeks', (tester) async {
    await pumpChat(tester, _Chat(shown: [_message('m0', 'Hi')]));
    await ask(tester, 'What did I agree with Anna?');
    await tester.tap(find.byKey(const ValueKey('chat_agent_offer_dismiss')));
    await tester.pump();
    expect(find.byType(ChatAgentOffer), findsNothing);
    expect(SharedPreferencesUtil().getInt(AgentCardGate.chatOfferDismissedAtKey('u1')), isPositive);

    await SharedPreferencesUtil().remove(AgentCardGate.chatOfferDismissedAtKey('u1'));
    await SharedPreferencesUtil().remove(AgentCardGate.chatOfferDayKey('u1'));
    AgentCardGate.instance.saveAiTools({AiTool.claude});
    await ask(tester, 'And when?');
    await tester.tap(text(_offerTitle));
    await settleRenderFrames(tester);
    final page = tester.widget<IntegrationsPage>(find.byType(IntegrationsPage));
    expect(page.surface.wireName, 'chat');
    expect(page.start, HostedAgent.claude);
    await close(tester);
  });

  testWidgets('no offer under an answer that is about an agent', (tester) async {
    await pumpChat(
      tester,
      _Chat(
        shown: [_message('m0', 'Hi')],
        more: {
          'content_blocks': [
            {'type': 'connectAgent', 'id': 'c1', 'messageId': 'm1'},
          ],
        },
      ),
    );
    await ask(tester, 'Book a table');
    expect(find.byType(ChatAgentOffer), findsNothing);
    await close(tester);
  });

  testWidgets('the agent named in onboarding is the one the chip connects', (tester) async {
    AgentCardGate.instance.saveAiTools({AiTool.chatgpt});
    await pumpChat(tester, _Chat());
    expect(text('Connect ChatGPT'), findsOneWidget);
    await tester.tap(find.byKey(_connectChip));
    await settleRenderFrames(tester);
    expect(tester.widget<IntegrationsPage>(find.byType(IntegrationsPage)).start, HostedAgent.chatGpt);
    await close(tester);
  });

  testWidgets('with the pendant button on ChatGPT the chip says what a press does', (tester) async {
    await pairPendant();
    LeadAgentState.instance.record(HostedAgent.chatGpt.id, uid: 'u1');
    await pumpChat(tester, _Chat(shown: [_message('m0', 'Hi')]), connected: () async => true);
    expect(find.byKey(_pressChip), findsOneWidget);
    expect(text('Press once to talk to ChatGPT'), findsOneWidget);
    await captureRenderFrame(tester, 'chat-press-chip-light');
    await close(tester);
  });

  testWidgets('a press is not promised where one press does not ask', (tester) async {
    LeadAgentState.instance.record(HostedAgent.chatGpt.id, uid: 'u1');
    Future<void> expectNoPress() async {
      await pumpChat(tester, _Chat(), connected: () async => true);
      expect(find.byKey(_pressChip), findsNothing);
      expect(find.byKey(_buttonChip), findsNothing);
      await close(tester);
    }

    await expectNoPress();
    await pairPendant();
    await SharedPreferencesUtil().saveDoubleTapAction(3);
    await expectNoPress();
    await SharedPreferencesUtil().saveDoubleTapAction(0);
    SharedPreferencesUtil().omiButtonActionsEnabled = false;
    await expectNoPress();
  });

  testWidgets('connected, with the button still on Omi: the chip leads to the button', (tester) async {
    await pairPendant();
    await pumpChat(tester, _Chat(), connected: () async => true);
    expect(text('Pendant Button'), findsOneWidget);
    await close(tester);
  });

  testWidgets('a connection of the account that just left is not shown for the next one', (tester) async {
    await pairPendant();
    final pendant = SharedPreferencesUtil().accountSavedDevice;
    final first = Completer<bool>();
    var checks = 0;
    await pumpChat(tester, _Chat(), connected: () => ++checks == 1 ? first.future : throw Exception('offline'));
    SharedPreferencesUtil().uid = 'u2';
    await SharedPreferencesUtil().btDeviceSet(pendant);
    first.complete(true);
    await settleRenderFrames(tester);
    Future<void> expectNoChip() async {
      expect(pendantPressAsks(), isTrue);
      expect(find.byType(ChatComposerChip), findsNothing);
      expect(SharedPreferencesUtil().getBool(AgentCardGate.connectedKey('u2')), isFalse);
      await close(tester);
    }

    await expectNoChip();
    await pumpChat(tester, _Chat(), connected: () async => throw Exception('offline'));
    await expectNoChip();
  });

  testWidgets('offline, or without AI tools, the chip says nothing', (tester) async {
    await pumpChat(tester, _Chat(), connected: () async => throw Exception('offline'));
    expect(find.byType(ChatComposerChip), findsNothing);
    await close(tester);
    AgentCardGate.instance.saveAiTools({AiTool.none});
    await pumpChat(tester, _Chat());
    expect(find.byType(ChatComposerChip), findsNothing);
    await close(tester);
  });

  testWidgets('a chat with an app keeps its chip, the way back to Omi', (tester) async {
    final app = App.fromJson({
      'id': 'a1',
      'name': 'Coach',
      'author': 'Omi',
      'description': '',
      'image': '',
      'capabilities': ['chat'],
      'category': 'other',
      'approved': true,
      'status': 'approved',
      'enabled': true,
    });
    await pumpChat(tester, _Chat()..chatApps = [app], apps: AppProvider()..selectedChatAppId = 'a1');
    expect(find.byKey(_connectChip), findsNothing);
    await tester.tap(find.byKey(_appChip));
    await settleRenderFrames(tester, frames: 10);
    expect(text('Omi'), findsOneWidget);
    await close(tester);
  });

  testWidgets('Clear Chat is at the end of the attach menu, once there is something to clear', (tester) async {
    await pumpChat(tester, _Chat());
    await tester.tap(find.byTooltip('Add attachment'));
    await settleRenderFrames(tester, frames: 10);
    expect(text('Choose File'), findsOneWidget);
    expect(text('Clear Chat'), findsNothing);
    await close(tester);

    await pumpChat(tester, _Chat(shown: [_message('m0', 'Hi')]));
    await tester.tap(find.byTooltip('Add attachment'));
    await settleRenderFrames(tester, frames: 10);
    expect(tester.getTopLeft(text('Clear Chat')).dy, greaterThan(tester.getTopLeft(text('Choose File')).dy));
    await captureRenderFrame(tester, 'chat-clear-in-menu-light');
    await tester.tap(text('Clear Chat'));
    await settleRenderFrames(tester, frames: 10);
    expect(text('Clear Chat?'), findsOneWidget);
    await close(tester);
  });

  testWidgets('a long chip leaves room for the mic on a small phone with large text', (tester) async {
    await pairPendant();
    LeadAgentState.instance.record(HostedAgent.chatGpt.id, uid: 'u1');
    tester.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await pumpChat(tester, _Chat(shown: [_message('m0', 'Hi')]),
        connected: () async => true, viewport: const Size(320, 568));
    expect(tester.takeException(), isNull);
    expect(tester.getTopRight(find.byKey(_pressChip)).dx,
        lessThanOrEqualTo(tester.getTopLeft(find.byTooltip('Start voice recording')).dx));
    await close(tester);
  });

  testWidgets('a queued pendant question turns to delivered while the chat is open', (tester) async {
    Map<String, Object?> sent(String status) =>
        {'routed_to_agent_key_id': 'key-1', 'routed_to_agent_name': 'Hermes', 'delivery_status': status};
    var reads = 0;
    final chat = MessageProvider()
      ..messages = [
        for (final id in ['q1', 'q2']) _message(id, 'What is on today?', mine: true, more: sent('pending')),
      ]
      ..legacyMessagesLoader = ({appId, dropdownSelected = false}) async {
        reads++;
        return [
          for (final id in ['q1', 'q2']) _message(id, 'What is on today?', mine: true, more: sent('delivered')),
        ];
      };
    await pumpRenderApp(
      tester,
      Scaffold(body: Column(children: [for (final message in chat.messages) HumanMessage(message: message)])),
      providers: [ChangeNotifierProvider<MessageProvider>(create: (_) => chat)],
    );
    expect(text('Sent to Hermes · Queued'), findsNWidgets(2));
    await tester.pump(const Duration(seconds: 4));
    await tester.pump();
    expect(text('Sent to Hermes · Delivered'), findsNWidgets(2));
    expect(reads, 1);
    await tester.pump(const Duration(minutes: 3));
    expect(reads, 1, reason: 'nothing left to follow');
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
