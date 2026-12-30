import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/backend/http/api/chat_sessions.dart';
import 'package:omi/backend/http/api/messages.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

ServerMessage _message(String text, {MessageSender sender = MessageSender.human}) =>
    ServerMessage(text, DateTime.utc(2026), text, sender, MessageType.text, null, false, [], [], []);

class _Threads {
  final reads = <String>[];
  final sends = <(String?, String?)>[];
  final rows = <String, List<String>>{
    'conv_walk': ['Walk only']
  };

  Future<http.Response> history(ApiRequest request) async {
    final uri = Uri.parse(request.url);
    expect((request.method, uri.path), ('GET', '/v2/messages'));
    final session = uri.queryParameters['chat_session_id']!;
    reads.add(session);
    return http.Response(
        jsonEncode([
          for (final (index, text) in (rows[session] ?? <String>[]).indexed)
            {
              'id': text,
              'created_at': DateTime.utc(2026, 1, 1, 0, index).toIso8601String(),
              'text': text,
              'type': 'text',
              'sender': 'human'
            }
        ]),
        200);
  }

  Stream<ServerMessageChunk> reply(String text,
      {String? appId, List<String>? filesId, ChatPageContext? context, String? chatSessionId}) async* {
    expect(appId, isNull);
    sends.add((chatSessionId, context?.id));
    (rows[chatSessionId!] ??= []).add(text);
    yield ServerMessageChunk('reply', '', MessageChunkType.done, message: _message('Answer', sender: MessageSender.ai));
  }
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    VisibilityDetectorController.instance.updateInterval = Duration.zero;
    PlatformManager.initializeForLocalHarness();
  });

  testWidgets('Ask Omi sends and resumes only this conversation, leaving Home and its draft untouched', (tester) async {
    final server = _Threads();
    final home =
        MessageProvider(sessionsApi: ChatSessionsApi(baseUrl: 'https://example.invalid/', send: server.history))
          ..messages = [_message('Private Home question')]
          ..chatSessionId = 'home'
          ..replyStreamOverride = server.reply;
    SharedPreferencesUtil()
      ..cachedMessages = home.messages
      ..chatMessageDraft = 'Home draft';
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider(create: (_) => home),
        ChangeNotifierProvider(create: (_) => AppProvider()),
        ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
        ChangeNotifierProvider(create: (_) => HomeProvider()),
        ChangeNotifierProvider(create: (_) => VoiceRecorderProvider()),
        ChangeNotifierProvider(create: (_) => ConversationProvider(isSignedIn: () => false)),
        ChangeNotifierProvider(
            create: (_) => IntegrationProvider(
                fetchStatus: (_) async => null,
                saveStatus: (_, __) async => false,
                deleteStatus: (_) async => false,
                persistPref: (_, __) async {})),
      ],
      child: MaterialApp(
        theme: ThemeData.dark(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: Builder(
            builder: (context) => Scaffold(
                    body: Column(children: [
                  for (final id in ['dinner', 'walk'])
                    TextButton(
                        onPressed: () => openChatSheet<void>(context,
                            ChatPage(initialChatContext: ChatPageContext(type: 'conversation', id: id, title: id))),
                        child: Text(id)),
                ]))),
      ),
    ));
    Future<void> open(String id) async {
      await tester.tap(find.text(id));
      await tester.pump();
      expect(find.text('Private Home question'), findsNothing);
      await tester.pumpAndSettle();
      expect(find.text('About: $id'), findsOneWidget);
      expect(find.text('Home draft'), findsNothing);
      expect(tester.element(find.byType(ChatPage)).read<MessageProvider>().chatSessionId, 'conv_$id');
    }

    Future<void> close() async {
      await tester.tap(find.byKey(const Key('chat_close')));
      await tester.pumpAndSettle();
      expect(home.messages.single.text, 'Private Home question');
      expect(home.chatSessionId, 'home');
      expect(SharedPreferencesUtil().cachedMessages.single.text, 'Private Home question');
      expect(SharedPreferencesUtil().chatMessageDraft, 'Home draft');
    }

    Future<void> send(String text) async {
      await tester.enterText(find.byKey(const ValueKey('omi.chat.input')), text);
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('omi.chat.send')));
      await tester.pumpAndSettle();
    }

    await open('dinner');
    await send('What time?');
    final chip = find.ancestor(of: find.text('About: dinner'), matching: find.byType(Row)).first;
    await tester.tap(find.descendant(of: chip, matching: find.byIcon(Icons.close)));
    await tester.pumpAndSettle();
    expect(find.text('About: dinner'), findsNothing);
    await send('Make this shorter');
    expect(server.sends, [('conv_dinner', 'dinner'), ('conv_dinner', null)]);
    await close();
    await open('walk');
    expect(find.text('Walk only'), findsOneWidget);
    expect(find.text('What time?'), findsNothing);
    await close();
    await open('dinner');
    expect(find.text('Make this shorter'), findsOneWidget);
    expect(find.text('Walk only'), findsNothing);
    await close();
    expect(server.reads, ['conv_dinner', 'conv_walk', 'conv_dinner']);
    await tester.pumpWidget(const SizedBox());
  });

  test('throwing history cannot restore the Home cache', () async {
    SharedPreferencesUtil().cachedMessages = [_message('private')];
    final home = MessageProvider(
        sessionsApi:
            ChatSessionsApi(baseUrl: 'https://example.invalid/', send: (_) async => throw StateError('bad response')));
    final thread = home.forConversation('conv_dinner');
    addTearDown(home.dispose);
    addTearDown(thread.dispose);
    await thread.refreshMessages();
    expect(thread.historyProblem, isNotNull);
    expect(thread.messages, isEmpty);
    expect(thread.chatSessionId, 'conv_dinner');
  });

  test('closing during a reply cancels it without notifying a disposed provider or changing Home', () async {
    final pending = StreamController<ServerMessageChunk>();
    final home = MessageProvider()..messages = [_message('Home')];
    addTearDown(home.dispose);
    home.replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) => pending.stream;
    final thread = home.forConversation('conv_dinner');
    final sending = thread.sendMessageStreamToServer('What time?');
    await Future<void>.delayed(Duration.zero);
    expect(thread.canStopReply, isTrue);
    thread.dispose();
    await sending;
    await pending.close();
    expect(home.messages.single.text, 'Home');
    expect(home.canStopReply, isFalse);
  });
}
