import 'package:omi/backend/http/api/messages.dart' show ChatPageContext;
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/backend/http/api/chat_sessions.dart';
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

// Keep real popup navigation, composer and send state; only backend I/O is replaced.
class _Messages extends MessageProvider {
  _Messages(ChatSessionsApi api) : super(sessionsApi: api);
  @override
  Future<void> fetchChatApps() async {}

  int refreshCalls = 0;
  @override
  Future<void> refreshMessages({bool dropdownSelected = false}) async {
    refreshCalls++; // The current-thread read is empty in this widget fixture.
  }
}

class _HistoryServer {
  final requests = <ApiRequest>[];
  int readStatus = 200;

  http.Response transcript(String id) => http.Response(
      jsonEncode([
        {
          'id': '$id-question',
          'text': 'Question from $id',
          'sender': 'human',
          'created_at': '2026-09-29T01:00:00Z',
          'type': 'text',
        },
        {
          'id': '$id-answer',
          'text': 'Answer from $id',
          'sender': 'ai',
          'created_at': '2026-09-29T01:01:00Z',
          'type': 'text',
          'content_blocks': [
            {'type': 'followUp', 'text': 'What should I do next?'}
          ],
        },
      ]),
      readStatus);

  Future<http.Response> send(ApiRequest request) async {
    requests.add(request);
    final uri = Uri.parse(request.url);
    if (request.method != 'GET') throw StateError('Opening history must be read-only: ${request.method}');
    if (uri.path == '/v2/chat-sessions') {
      return http.Response(
          jsonEncode([
            for (final id in ['first', 'second'])
              {'id': id, 'title': 'Saved $id', 'message_count': 2, 'updated_at': '2026-09-29T01:01:00Z'},
          ]),
          200);
    }
    if (uri.path == '/v2/messages') {
      return transcript(uri.queryParameters['chat_session_id']!);
    }
    throw StateError('Unexpected request: ${uri.path}');
  }
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    VisibilityDetectorController.instance.updateInterval = Duration.zero;
    PlatformManager.initializeForLocalHarness();
  });

  Future<_Messages> pumpChat(WidgetTester tester, _HistoryServer server,
      {String? draft, bool empty = false, ChatPageContext? scope}) async {
    final provider = _Messages(ChatSessionsApi(baseUrl: 'https://example.invalid/', send: server.send))
      ..messages = [
        ServerMessage('current', DateTime.utc(2026), 'Current conversation', MessageSender.human, MessageType.text,
            null, false, [], [], []),
      ];
    if (empty) provider.messages.clear();
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<MessageProvider>(create: (_) => provider),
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
                body: TextButton(
                    onPressed: () =>
                        openChatSheet<void>(context, ChatPage(initialDraft: draft, initialChatContext: scope)),
                    child: const Text('Open chat')))),
      ),
    ));
    await tester.tap(find.text('Open chat'));
    await tester.pumpAndSettle();
    return provider;
  }

  Future<void> seedReply(WidgetTester tester) async {
    final provider = tester.element(find.byType(ChatPage)).read<MessageProvider>();
    provider.messages = (jsonDecode(_HistoryServer().transcript('first').body) as List)
        .map((row) => ServerMessage.fromJson(row as Map<String, dynamic>))
        .toList();
    provider.notifyListeners();
    await tester.pumpAndSettle();
  }

  testWidgets('closing and reopening chat keeps the same messages without creating a session', (tester) async {
    final server = _HistoryServer();
    final provider = await pumpChat(tester, server);
    final messages = provider.messages;
    for (var i = 0; i < 3; i++) {
      await tester.tap(find.byKey(const Key('chat_close')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Open chat'));
      await tester.pumpAndSettle();
      expect(identical(provider.messages, messages), isTrue);
      expect(find.text('Current conversation'), findsOneWidget);
      expect(provider.isFreshChat, isFalse);
      expect(provider.chatSessionId, isNull);
    }
    expect(server.requests, isEmpty);
    expect(provider.refreshCalls, 0);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('single chat has no history control and keeps its dismissal handle centered', (tester) async {
    await pumpChat(tester, _HistoryServer());
    expect(find.byKey(const Key('chat_history')), findsNothing);
    expect(find.text('Past chats'), findsNothing);
    expect(find.text('New Chat'), findsNothing);
    expect(tester.getCenter(find.byKey(const Key('chat_drag_handle'))).dx,
        closeTo(tester.getCenter(find.byType(ChatPage)).dx, 1));
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('an empty provider reloads the current chat without marking it as a new session', (tester) async {
    final server = _HistoryServer();
    final provider = await pumpChat(tester, server, empty: true);
    expect(provider.refreshCalls, 1);
    expect(provider.isFreshChat, isFalse);
    expect(provider.chatSessionId, isNull);
    expect(server.requests, isEmpty);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a starter and typed draft survive tapping the composer and keyboard resizing', (tester) async {
    final server = _HistoryServer();
    await pumpChat(tester, server, empty: true);
    await tester.tap(find.byKey(const Key('chat_starter_goal')));
    await tester.pumpAndSettle();
    final input = find.byKey(const ValueKey('omi.chat.input'));
    String draft() => tester.widget<TextField>(input).controller!.text;
    expect(draft(), 'Help me set a goal');
    await tester.tap(input);
    await tester.enterText(input, 'Help me set a goal for tomorrow');
    tester.view.viewInsets = const FakeViewPadding(bottom: 250);
    addTearDown(tester.view.resetViewInsets);
    await tester.pumpAndSettle();
    await tester.tap(input);
    await tester.pumpAndSettle();
    expect(draft(), 'Help me set a goal for tomorrow');
    expect(server.requests, isEmpty, reason: 'Selecting or editing a starter does not send or delete');
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('reopening during a send preserves the active reply and conversation', (tester) async {
    final server = _HistoryServer();
    final provider = await pumpChat(tester, server);
    provider.setSendingMessage(true);
    await tester.pump();
    await tester.tap(find.byKey(const Key('chat_close')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Open chat'));
    await tester.pumpAndSettle();
    expect(provider.sendingMessage, isTrue);
    expect(provider.messages.single.text, 'Current conversation');
    expect(provider.isFreshChat, isFalse);
    expect(server.requests, isEmpty);
    provider.setSendingMessage(false);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Send stays enabled while history is still loading and reaches the streamer', (tester) async {
    final provider = await pumpChat(tester, _HistoryServer());
    provider.isLoadingMessages = true;
    provider.notifyListeners();
    await tester.pump();

    final sends = <String>[];
    provider.replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
      sends.add(text);
      yield ServerMessageChunk(
        'answer',
        'Done',
        MessageChunkType.done,
        message: ServerMessage('answer', DateTime.utc(2026, 9, 29, 2), 'Done', MessageSender.ai, MessageType.text, null,
            false, [], [], []),
      );
    };
    await tester.enterText(find.byKey(const ValueKey('omi.chat.input')), 'hello while loading');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('omi.chat.send')));
    await tester.pumpAndSettle();

    expect(sends, ['hello while loading']);
    expect(provider.isLoadingMessages, isFalse);
    expect(provider.messages.last.text, 'Done');
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('day scope floats over the list and dismissing it restores the end inset', (tester) async {
    await pumpChat(tester, _HistoryServer(),
        scope:
            const ChatPageContext(type: 'recap', title: 'December 11', startDate: '2026-12-11', endDate: '2026-12-11'));
    final pill = find.textContaining('December 11');
    expect(pill, findsOneWidget);
    final list = find.byWidgetPredicate(
        (w) => w is ListView && w.controller == tester.state<ChatPageState>(find.byType(ChatPage)).scrollController);
    double inset() => (tester.widget<ListView>(list).padding! as EdgeInsets).bottom;
    final scoped = inset();
    expect(tester.getRect(list).contains(tester.getCenter(pill)), isTrue);
    await tester.tap(pill);
    await tester.pumpAndSettle();
    expect(pill, findsNothing);
    expect(inset(), lessThan(scoped));
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('saved follow-ups neither appear nor send a new turn', (tester) async {
    final server = _HistoryServer();
    final provider = await pumpChat(tester, server);
    await seedReply(tester);
    expect(provider.messages.last.followUpQuestion, isNotNull);
    expect(find.byKey(const Key('chat_followup_chip')), findsNothing);
    expect(find.text(provider.messages.last.followUpQuestion!), findsNothing);
    expect(provider.chatMutationInProgress, isFalse);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('pulling down from the header closes chat; nudges and transcript drags do not', (tester) async {
    final server = _HistoryServer();
    await pumpChat(tester, server);
    final handle = find.byKey(const Key('chat_drag_handle'));
    await tester.drag(handle, const Offset(0, -90));
    await tester.pumpAndSettle();
    expect(find.byType(ChatPage), findsOneWidget);
    await tester.drag(handle, const Offset(0, 20));
    await tester.pumpAndSettle();
    expect(find.byType(ChatPage), findsOneWidget);
    await tester.drag(find.text('Current conversation'), const Offset(0, 100));
    await tester.pumpAndSettle();
    expect(find.byType(ChatPage), findsOneWidget);
    await tester.drag(handle, const Offset(0, 220));
    await tester.pumpAndSettle();
    expect(find.byType(ChatPage), findsNothing);
    expect(find.text('Open chat'), findsOneWidget);
    expect(server.requests, isEmpty);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('the popup tracks the finger and a short drag settles back without losing the draft', (tester) async {
    await pumpChat(tester, _HistoryServer(), draft: 'Keep this draft');
    final page = find.byType(ChatPage);
    final navigator = Navigator.of(tester.element(page));
    final gesture = await tester.startGesture(tester.getCenter(find.byKey(const Key('chat_drag_handle'))));
    await gesture.moveBy(const Offset(0, 90));
    await tester.pump();
    expect(tester.getTopLeft(page).dy, closeTo(90, 1));
    await gesture.moveBy(const Offset(0, -30));
    await tester.pump();
    expect(tester.getTopLeft(page).dy, closeTo(60, 1));
    await tester.pump(const Duration(milliseconds: 200));
    await gesture.up();
    await tester.pump(const Duration(milliseconds: 60));
    expect(tester.getTopLeft(page).dy, inExclusiveRange(0, 60));
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(page).dy, closeTo(0, 1));
    expect(navigator.userGestureInProgress, isFalse);
    expect(tester.widget<TextField>(find.byKey(const ValueKey('omi.chat.input'))).controller!.text, 'Keep this draft');
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a cancelled pointer restores the popup and a committed pull continues from its release position',
      (tester) async {
    await pumpChat(tester, _HistoryServer());
    final page = find.byType(ChatPage);
    final navigator = Navigator.of(tester.element(page));
    final handle = find.byKey(const Key('chat_drag_handle'));
    var gesture = await tester.startGesture(tester.getCenter(handle));
    await gesture.moveBy(const Offset(0, 90));
    await tester.pump();
    await gesture.cancel();
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(page).dy, closeTo(0, 1));
    expect(navigator.userGestureInProgress, isFalse);
    gesture = await tester.startGesture(tester.getCenter(handle));
    await gesture.moveBy(const Offset(0, 240));
    await tester.pump();
    final releaseY = tester.getTopLeft(page).dy;
    await tester.pump(const Duration(milliseconds: 200));
    await gesture.up();
    await tester.pump();
    expect(tester.getTopLeft(page).dy, closeTo(releaseY, 1), reason: 'Closing must not jump back to the top');
    await tester.pump(const Duration(milliseconds: 60));
    expect(tester.getTopLeft(page).dy, greaterThan(releaseY));
    await tester.pumpAndSettle();
    expect(find.byType(ChatPage), findsNothing);
    expect(navigator.userGestureInProgress, isFalse);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a route removed mid-drag releases its gesture without popping the parent twice', (tester) async {
    await pumpChat(tester, _HistoryServer());
    final navigator = Navigator.of(tester.element(find.byType(ChatPage)));
    final gesture = await tester.startGesture(tester.getCenter(find.byKey(const Key('chat_drag_handle'))));
    await gesture.moveBy(const Offset(0, 80));
    await tester.pump();
    navigator.pop();
    await gesture.cancel();
    await tester.pumpAndSettle();
    expect(find.text('Open chat'), findsOneWidget);
    expect(navigator.canPop(), isFalse);
    expect(navigator.userGestureInProgress, isFalse);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Reduce Motion keeps the popup stationary during a pull and still permits dismissal', (tester) async {
    tester.platformDispatcher.accessibilityFeaturesTestValue = const FakeAccessibilityFeatures(disableAnimations: true);
    addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);
    await pumpChat(tester, _HistoryServer());
    final page = find.byType(ChatPage);
    final navigator = Navigator.of(tester.element(page));
    final gesture = await tester.startGesture(tester.getCenter(find.byKey(const Key('chat_drag_handle'))));
    await gesture.moveBy(const Offset(0, 240));
    await tester.pump();
    expect(tester.getTopLeft(page).dy, 0);
    await gesture.up();
    await tester.pumpAndSettle();
    expect(find.byType(ChatPage), findsNothing);
    expect(navigator.userGestureInProgress, isFalse);
    await tester.pumpWidget(const SizedBox());
  });
}
