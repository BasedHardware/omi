// The card under a request that went to the person's agent, in every state, and the one that asks to connect an
// agent. Images: --dart-define=OMI_RENDER_OUTPUT=<dir>.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/agent_delivery.dart';
import 'package:omi/backend/schema/lead_agent.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/chat/widgets/ai_message.dart';
import 'package:omi/pages/chat/widgets/user_message.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/render_shells.dart';

const _chatGpt = 'agent:chatgpt';

ServerMessage _asked(String id, String text, {String? agentId, String? agent, String? status, String? error}) =>
    ServerMessage.fromJson({
      'id': id,
      'created_at': '2026-12-27T12:00:00Z',
      'text': text,
      'sender': 'human',
      'type': 'text',
      if (agentId != null) 'routed_to_agent_key_id': agentId,
      if (agent != null) 'routed_to_agent_name': agent,
      if (status != null) 'delivery_status': status,
      if (error != null) 'delivery_error': error,
    });

ServerMessage _line(
  String forId,
  String task, {
  String agentId = _chatGpt,
  String agent = 'ChatGPT',
  String status = 'delivered',
  String? error,
  String? text,
  String? summary,
}) =>
    ServerMessage.fromJson({
      'id': 'line-$forId',
      'created_at': '2026-12-27T12:00:02Z',
      'text': text ?? summary ?? 'Sent to $agent',
      'sender': 'ai',
      'type': 'text',
      'content_blocks': [
        {
          'type': 'agentHandoff',
          'id': 'handoff_$forId',
          'messageId': forId,
          'agentId': agentId,
          'agentName': agent,
          'task': task,
          'summary': summary ?? 'Sent to $agent',
          'deliveryStatus': status,
          'deliveryError': error,
        },
      ],
    });

ServerMessage _connect(String forId) => ServerMessage.fromJson({
      'id': 'line-$forId',
      'created_at': '2026-12-27T12:00:02Z',
      'text': "Connect an agent and I'll pass this on.",
      'sender': 'ai',
      'type': 'text',
      'content_blocks': [
        {'type': 'connectAgent', 'id': 'connect_$forId', 'messageId': forId},
      ],
    });

ServerMessage _question(String forId, String task, {bool followUp = false, bool takesButton = false}) =>
    ServerMessage.fromJson({
      'id': 'line-$forId',
      'created_at': '2026-12-27T12:00:02Z',
      'text': 'Send this${followUp ? ' and what we said just before' : ''} to ChatGPT?',
      'sender': 'ai',
      'type': 'text',
      'content_blocks': [
        {
          'type': 'askAgent',
          'id': 'ask_$forId',
          'messageId': forId,
          'agentId': _chatGpt,
          'agentName': 'ChatGPT',
          'task': task,
          'earlierMessages': followUp,
          'takesButton': takesButton,
        },
      ],
    });

const _recentToo = 'Recent chat messages are sent too.';
const _button = 'ChatGPT will also answer your pendant button instead of Omi. You can change that in Integrations.';
const _nextTime = 'Next time Omi sends right away, with recent messages if needed.';

AgentDelivery _delivery(AgentDeliveryState state, {String name = 'ChatGPT'}) =>
    AgentDelivery(agentId: _chatGpt, agentName: name, state: state);

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    PlatformManager.initializeForLocalHarness();
    Env.overrideApiBaseUrl('http://127.0.0.1:9/');
    SharedPreferences.setMockInitialValues({'uid': 'u1'});
    await SharedPreferencesUtil.init();
  });
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  Future<MessageProvider> pump(
    WidgetTester tester,
    List<ServerMessage> messages, {
    Brightness brightness = Brightness.light,
    MessageProvider? provider,
  }) async {
    final chat = provider ?? MessageProvider();
    chat.messages = [...messages];
    await pumpRenderApp(
      tester,
      Scaffold(
        body: SafeArea(
          child: Consumer<MessageProvider>(
            builder: (_, chat, __) => ListView(
              padding: const EdgeInsets.all(16),
              children: [
                for (final message in chat.messages)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 16),
                    child: message.sender == MessageSender.human
                        ? HumanMessage(message: message)
                        : AIMessage(
                            message: message,
                            sendMessage: (_) {},
                            displayOptions: false,
                            updateConversation: (_) {},
                            setMessageNps: (_, {reason}) {},
                          ),
                  ),
              ],
            ),
          ),
        ),
      ),
      brightness: brightness,
      fresh: brightness == Brightness.light,
      providers: [ChangeNotifierProvider<MessageProvider>(create: (_) => chat)],
    );
    return chat;
  }

  /// Leaves the page, so that no later check outlives the test.
  Future<void> close(WidgetTester tester) => tester.pumpWidget(const SizedBox.shrink());

  for (final brightness in Brightness.values) {
    testWidgets('the approved pictures, ${brightness.name}', (tester) async {
      await pump(
        tester,
        [
          _asked('m1', 'Text Anna that I’m running 10 minutes late',
              agentId: _chatGpt, agent: 'ChatGPT', status: 'delivered'),
          _line('m1', 'Text Anna that I’m running 10 minutes late'),
          _asked('m2', 'Text Peter hi on Telegram', agentId: 'key-1', agent: 'Chief of Staff', status: 'delivered'),
          _line('m2', 'Text Peter hi on Telegram', agentId: 'key-1', agent: 'Chief of Staff'),
          _asked('m3', 'Book a table for two tonight at 8'),
          _connect('m3'),
        ],
        brightness: brightness,
      );
      expect(find.text('Sent to ChatGPT'), findsOneWidget, reason: 'the card replaces the line it says the same as');
      expect(find.text('Sent to Chief of Staff'), findsOneWidget);
      expect(find.text('Delivered'), findsNWidgets(2));
      expect(find.byKey(const ValueKey('sent_to_agent')), findsNothing, reason: 'the card says it');
      expect(find.textContaining("Connect an agent and I'll pass this on."), findsOneWidget);
      expect(find.text('Connect an Agent'), findsOneWidget);
      expect(tester.getTopLeft(find.byType(MessageActionBar)).dy,
          greaterThan(tester.getBottomLeft(find.text('Connect an Agent')).dy),
          reason: 'the card belongs to the text above it');
      await captureRenderFrame(tester, 'cards-${brightness.name}');
      await close(tester);
    });

    testWidgets('requests that did not arrive, ${brightness.name}', (tester) async {
      await pump(
        tester,
        [
          _line('m1', 'Text Anna that I’m late',
              status: 'pending', error: 'failed', summary: 'ChatGPT did not get that'),
          _line('m2', 'Order more coffee filters',
              status: 'pending', error: 'limit', summary: 'ChatGPT is at its limit'),
          _line('m3', 'Cancel my gym membership',
              status: 'pending', error: 'not_connected', summary: 'ChatGPT is not connected'),
          _line('m4', 'Fix the login bug', agentId: 'key-1', agent: 'Hermes', status: 'pending'),
          _line('m5', 'Text Anna that I’m late', text: 'I passed it to ChatGPT.'),
        ],
        brightness: brightness,
      );
      expect(find.text('Not delivered'), findsOneWidget);
      expect(find.text('ChatGPT is at its limit'), findsOneWidget);
      expect(find.text('ChatGPT is not connected'), findsOneWidget);
      expect(find.text('Try Again'), findsNWidgets(2));
      expect(find.text('Reconnect'), findsOneWidget);
      expect(find.text('Queued'), findsOneWidget);
      expect(find.textContaining('I passed it to ChatGPT.'), findsOneWidget, reason: 'Omi’s own answer stays');
      await captureRenderFrame(tester, 'undelivered-${brightness.name}');
      await close(tester);
    });
  }

  for (final brightness in Brightness.values) {
    testWidgets('the question, and what a yes and a no turn it into, ${brightness.name}', (tester) async {
      final answers = <(String, String, bool)>[];
      final provider = MessageProvider()
        ..handoffAnswerer = (id, {required agentId, required send}) async {
          answers.add((id, agentId, send));
          await Future<void>.delayed(const Duration(milliseconds: 200));
          return (delivery: send ? _delivery(AgentDeliveryState.delivered) : null, tookButton: false);
        };
      await pump(
        tester,
        [
          _asked('m1', 'Text Anna that I’m running 10 minutes late'),
          _question('m1', 'Text Anna that I’m running 10 minutes late'),
          _asked('m2', 'And tell Bob too'),
          _question('m2', 'And tell Bob too', followUp: true),
        ],
        brightness: brightness,
        provider: provider,
      );
      expect(find.text('Send this to ChatGPT?'), findsOneWidget);
      expect(find.text(_recentToo), findsOneWidget);
      expect(find.text(_nextTime), findsNWidgets(2));
      expect(find.text('Sent to ChatGPT'), findsNothing);
      await captureRenderFrame(tester, 'question-${brightness.name}');

      await tester.tap(find.text('Send').first);
      await tester.pump(const Duration(milliseconds: 50));
      await tester.tap(find.text('Not Now').first, warnIfMissed: false);
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.text('Sent to ChatGPT'), findsOneWidget);
      expect(find.text('Delivered'), findsOneWidget);

      await tester.tap(find.text('Not Now'));
      await tester.pump(const Duration(milliseconds: 300));
      expect(answers, [('m1', _chatGpt, true), ('m2', _chatGpt, false)]);
      expect(find.text("Not sent. Omi can't do this itself."), findsOneWidget);
      expect(find.text('Send'), findsNothing);
      expect(find.text(_recentToo), findsNothing);
      expect(find.text(_nextTime), findsNothing);
      await captureRenderFrame(tester, 'answered-${brightness.name}');
      await close(tester);
    });
  }

  testWidgets('the card says when a yes gives the agent the button that Omi has', (tester) async {
    await pump(tester, [
      _asked('m1', 'Book a table'),
      _question('m1', 'Book a table'),
      _asked('m2', 'And tell Bob too'),
      _question('m2', 'And tell Bob too', followUp: true, takesButton: true),
    ]);
    expect(find.text(_nextTime), findsNWidgets(2));
    expect(find.text(_button), findsOneWidget);
    await captureRenderFrame(tester, 'question-takes-button');
    await close(tester);
  });

  test('the answer to a yes says whether the agent got the button', () {
    const sent = {'routed_to_agent_key_id': _chatGpt, 'routed_to_agent_name': 'ChatGPT', 'delivery_status': 'pending'};
    expect(handoffAnswerFromJson({...sent, 'took_button': true}).tookButton, isTrue);
    final (:delivery, :tookButton) = handoffAnswerFromJson(sent);
    expect((delivery?.agentId, tookButton), (_chatGpt, false));
    expect(handoffAnswerFromJson(null), (delivery: null, tookButton: false));
  });

  for (final tookButton in [true, false]) {
    testWidgets('after a yes the chat says who has the button, and Undo gives it back ($tookButton)', (tester) async {
      final saved = <String?>[];
      final provider = MessageProvider()
        ..handoffAnswerer = ((_, {required agentId, required send}) async =>
            (delivery: _delivery(AgentDeliveryState.delivered), tookButton: tookButton))
        ..buttonSaver = (id) async {
          saved.add(id);
          if (saved.length == 1) throw Exception('offline');
          return LeadAgentStatus(leadAgentKeyId: id);
        };
      await pump(tester, [_question('m1', 'Book a table', takesButton: true)], provider: provider);
      await tester.tap(find.text('Send'));
      await settleRenderFrames(tester);
      expect(find.text('Sent to ChatGPT'), findsOneWidget);
      expect(find.text('Press once to talk to ChatGPT'), tookButton ? findsOneWidget : findsNothing);
      expect(LeadAgentState.instance.isActive, tookButton, reason: 'the next press asks the phone');
      if (tookButton) {
        await captureRenderFrame(tester, 'button-moved');
        provider.messages = []; // The card is gone, the offer is not.
        provider.notifyListeners();
        await tester.pump();
        await tester.tap(find.text('Undo'));
        await settleRenderFrames(tester);
        await tester.tap(find.text('Try Again'));
        await settleRenderFrames(tester);
        expect(saved, [null, null]);
        expect(LeadAgentState.instance.isActive, isFalse);
      }
      await close(tester);
      await tester.pump(const Duration(seconds: 10));
    });
  }

  testWidgets('answers from before stay after the chat was loaded again', (tester) async {
    await pump(tester, [
      _asked('m1', 'Text Anna', agentId: _chatGpt, agent: 'ChatGPT', status: 'delivered'),
      _question('m1', 'Text Anna'),
      _asked('m2', 'Order coffee')..deliveryError = 'declined',
      _question('m2', 'Order coffee'),
    ]);
    expect(find.text('Sent to ChatGPT'), findsOneWidget);
    expect(find.byKey(const ValueKey('sent_to_agent')), findsNothing);
    expect(find.text("Not sent. Omi can't do this itself."), findsOneWidget);
    expect(find.text('Send'), findsNothing);
    await close(tester);
  });

  testWidgets('a request that went along with a later one has no answer left', (tester) async {
    ServerMessage included(String id, String text) => _asked(id, text)..deliveryError = 'included';
    final answers = <String>[];
    final provider = MessageProvider()
      ..handoffAnswerer = ((id, {required agentId, required send}) async {
        answers.add(id);
        return (delivery: _delivery(AgentDeliveryState.delivered), tookButton: false);
      })
      ..legacyMessagesLoader = (({appId, dropdownSelected = false}) async =>
          [included('m0', 'Order coffee'), included('m1', 'Text Anna that I’m late')]);
    await pump(
      tester,
      [
        _asked('m0', 'Order coffee'),
        _connect('m0'),
        _asked('m1', 'Text Anna that I’m late'),
        _question('m1', 'Text Anna that I’m late'),
        _asked('m2', 'And tell Bob too'),
        _question('m2', 'And tell Bob too', followUp: true),
      ],
      provider: provider,
    );
    expect(find.text('Connect an Agent'), findsOneWidget);
    await tester.tap(find.text('Send').last);
    await settleRenderFrames(tester);
    expect(answers, ['m2']);
    expect(find.text('Sent to ChatGPT'), findsOneWidget);
    expect(find.text('Included in a later request.'), findsOneWidget);
    expect(find.text("Not sent. Omi can't do this itself."), findsNothing);
    expect(find.text('Send'), findsNothing);
    expect(find.text('Not Now'), findsNothing);
    expect(find.text('Connect an Agent'), findsNothing);
    await captureRenderFrame(tester, 'included');
    await close(tester);
  });

  for (final (error, line) in [
    ('included', 'Included in a later request.'),
    ('declined', "Not sent. Omi can't do this itself."),
  ]) {
    testWidgets('a card that was closed elsewhere says so instead of an error ($error)', (tester) async {
      final provider = MessageProvider()
        ..handoffAnswerer = ((_, {required agentId, required send}) async => throw const HandoffNotSentException())
        ..legacyMessagesLoader =
            (({appId, dropdownSelected = false}) async => [_asked('m1', 'Text Anna')..deliveryError = error]);
      await pump(tester, [_asked('m1', 'Text Anna'), _question('m1', 'Text Anna')], provider: provider);
      await tester.tap(find.text('Not Now'));
      await settleRenderFrames(tester);
      expect(find.text(line), findsOneWidget);
      expect(find.text('ChatGPT is not connected'), findsNothing);
      expect(find.text('Send'), findsNothing);
      await close(tester);
    });
  }

  testWidgets('an answer that does not get through can be given again', (tester) async {
    final failures = <Exception>[const HandoffNotSentException(), Exception('offline')];
    final provider = MessageProvider()
      ..handoffAnswerer = (_, {required agentId, required send}) async => throw failures.removeAt(0);
    await pump(tester, [_question('m1', 'Text Anna')], provider: provider);
    await tester.tap(find.text('Send'));
    await settleRenderFrames(tester);
    expect(find.text('ChatGPT is not connected'), findsOneWidget);
    await tester.tap(find.text('Send'));
    await settleRenderFrames(tester);
    expect(failures, isEmpty);
    expect(find.text('Send'), findsOneWidget);
    expect(find.text('Sent to ChatGPT'), findsNothing);
    await close(tester);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('large text and a long request fit', (tester) async {
    tester.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await pump(tester, [
      _line('m1', 'Text Anna that I’m late ' * 10, status: 'pending', error: 'failed'),
      _connect('m2'),
      _question('m3', 'Text Anna that I’m late ' * 10),
    ]);
    await captureRenderFrame(tester, 'large-text');
    await close(tester);
  });

  testWidgets('Try Again sends it once and shows what came of it', (tester) async {
    final sent = <String>[];
    var answer = AgentDeliveryState.atLimit;
    final provider = MessageProvider()
      ..handoffRetrier = (id) async {
        sent.add(id);
        await Future<void>.delayed(const Duration(milliseconds: 200));
        return _delivery(answer);
      };
    await pump(tester, [_line('m1', 'Text Anna', status: 'pending', error: 'failed')], provider: provider);
    final card = find.byKey(const Key('chat-block-agentHandoff-handoff_m1'));

    await tester.tap(card);
    await tester.pump(const Duration(milliseconds: 50));
    await tester.tap(card);
    await tester.pump(const Duration(milliseconds: 300));
    expect(sent, ['m1']);
    expect(find.text('ChatGPT is at its limit'), findsOneWidget);

    answer = AgentDeliveryState.delivered;
    await tester.tap(card);
    await tester.pump(const Duration(milliseconds: 300));
    expect(sent, ['m1', 'm1']);
    expect(find.text('Sent to ChatGPT'), findsOneWidget);
    expect(find.text('Delivered'), findsOneWidget);
    expect(find.text('Try Again'), findsNothing);
    await close(tester);
  });

  testWidgets('a request that may have arrived cannot be sent again', (tester) async {
    final asked = _asked('m1', 'Pay the invoice', agentId: 'agent:claude', agent: 'Claude', status: 'pending')
      ..deliveryError = 'unconfirmed';
    await pump(tester, [asked, _question('m1', 'Pay the invoice')..text = 'Send this to Claude?']);
    expect(find.text('Not confirmed'), findsOneWidget);
    expect(find.text('Pay the invoice'), findsNWidgets(2));
    expect(find.text('Claude may already have this. Check Claude before you ask again.'), findsOneWidget);
    expect(find.text('Sent to Claude'), findsNothing);
    expect(find.text('Try Again'), findsNothing);
    expect(find.text('Send'), findsNothing);
    await captureRenderFrame(tester, 'unconfirmed');
    await close(tester);
  });

  testWidgets('a retry that reaches nobody says so and stays possible', (tester) async {
    final answers = [() => null, () => throw Exception('offline')];
    final provider = MessageProvider()
      ..legacyMessagesLoader = (({appId, dropdownSelected = false}) async => [])
      ..handoffRetrier = (_) async => answers.removeAt(0)();
    await pump(tester, [_line('m1', 'Text Anna', status: 'pending', error: 'failed')], provider: provider);
    final card = find.byKey(const Key('chat-block-agentHandoff-handoff_m1'));
    await tester.tap(card);
    await settleRenderFrames(tester);
    expect(find.text('ChatGPT is not connected'), findsOneWidget);
    await tester.tap(card);
    await settleRenderFrames(tester);
    expect(find.text('Try Again'), findsOneWidget);
    expect(answers, isEmpty);
    await close(tester);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('a queued request turns into a delivered one while the card is there', (tester) async {
    var loads = 0;
    final asked = _asked('m1', 'Fix the login bug', agentId: 'key-1', agent: 'Hermes', status: 'pending');
    final done = _asked('m1', 'Fix the login bug', agentId: 'key-1', agent: 'Hermes', status: 'delivered');
    final provider = MessageProvider()
      ..legacyMessagesLoader = (({appId, dropdownSelected = false}) async => [++loads < 2 ? asked : done]);
    final line = _line('m1', 'Fix the login bug', agentId: 'key-1', agent: 'Hermes', status: 'pending')
      ..createdAt = DateTime.now();
    await pump(tester, [asked, line], provider: provider);
    expect(find.text('Queued'), findsOneWidget);
    await tester.pump(const Duration(seconds: 3));
    await tester.pump(const Duration(seconds: 5));
    await tester.pump();
    expect(find.text('Delivered'), findsOneWidget);
    await tester.pump(const Duration(minutes: 5));
    expect(loads, 2, reason: 'it stops looking once the request arrived');
    expect(provider.messages, hasLength(2));
    await close(tester);
  });

  testWidgets('a queued request is still followed after the person sends another message', (tester) async {
    var loads = 0;
    final asked = _asked('m1', 'Fix the login bug', agentId: 'key-1', agent: 'Hermes', status: 'pending');
    final done = _asked('m1', 'Fix the login bug', agentId: 'key-1', agent: 'Hermes', status: 'delivered');
    final provider = MessageProvider()
      ..legacyMessagesLoader = (({appId, dropdownSelected = false}) async => [++loads < 2 ? asked : done]);
    final line = _line('m1', 'Fix the login bug', agentId: 'key-1', agent: 'Hermes', status: 'pending')
      ..createdAt = DateTime.now();
    await pump(tester, [asked, line], provider: provider);
    expect(find.text('Queued'), findsOneWidget);
    provider.beginChatTurn();
    await tester.pump(const Duration(seconds: 3));
    await tester.pump(const Duration(seconds: 5));
    await tester.pump();
    expect(find.text('Delivered'), findsOneWidget);
    await close(tester);
  });

  testWidgets('a look that is under way at sign-out is the last one', (tester) async {
    var loads = 0;
    final answer = Completer<List<ServerMessage>>();
    final asked = _asked('m1', 'Fix the login bug', agentId: 'key-1', agent: 'Hermes', status: 'pending');
    final provider = MessageProvider()
      ..legacyMessagesLoader = (({appId, dropdownSelected = false}) {
        loads++;
        return answer.future;
      });
    final line = _line('m1', 'Fix the login bug', agentId: 'key-1', agent: 'Hermes', status: 'pending')
      ..createdAt = DateTime.now();
    await pump(tester, [asked, line], provider: provider);
    await tester.pump(const Duration(seconds: 3));
    expect(loads, 1);
    provider.clearUserData();
    answer.complete([asked]);
    await tester.pump(const Duration(minutes: 5));
    expect(loads, 1);
    expect(provider.messages, isEmpty);
    await close(tester);
  });

  testWidgets('an old queued request is left alone', (tester) async {
    var loads = 0;
    final provider = MessageProvider()
      ..legacyMessagesLoader = (({appId, dropdownSelected = false}) async {
        loads++;
        return [];
      });
    final line = _line('m1', 'Fix it', agentId: 'key-1', agent: 'Hermes', status: 'pending')
      ..createdAt = DateTime.now().subtract(const Duration(hours: 1));
    await pump(tester, [line], provider: provider);
    await tester.pump(const Duration(minutes: 5));
    expect(loads, 0);
    await close(tester);
  });

  testWidgets('Connect an Agent opens Integrations, and the question about the request then takes its place',
      (tester) async {
    final provider = MessageProvider()
      ..legacyMessagesLoader = (({appId, dropdownSelected = false}) async => [
            _asked('m1', 'Book a table'),
            _question('m1', 'Book a table'),
          ]);
    await pump(tester, [_asked('m1', 'Book a table'), _connect('m1')..id = 'other'], provider: provider);
    await tester.tap(find.byKey(const Key('chat-block-connectAgent-connect_m1')));
    await settleRenderFrames(tester);
    expect(find.byType(IntegrationsPage), findsOneWidget);
    tester.state<NavigatorState>(find.byType(Navigator).first).pop();
    await settleRenderFrames(tester);
    await tester.pump(const Duration(seconds: 3));
    await settleRenderFrames(tester);
    expect(find.text('Connect an Agent'), findsNothing);
    expect(find.text('Send this to ChatGPT?'), findsOneWidget);
    expect(find.text('Send'), findsOneWidget);
    await close(tester);
  });
}
