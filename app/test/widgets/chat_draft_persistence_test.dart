import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/backend/http/api/chat_sessions.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/streaming_error.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/chat_session.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _Sessions extends ChatSessionsApi {
  @override
  Future<ApiResult<List<ServerMessage>>> messages(String id, {int offset = 0, int limit = 100}) async =>
      const ApiSuccess([]);

  @override
  Future<ApiResult<String>> title(String id, List<ServerMessage> messages) async => const ApiSuccess('Title');
}

class _SlowSessions extends _Sessions {
  _SlowSessions(this.creation);
  final Completer<ApiResult<ChatSessionSummary>> creation;

  @override
  Future<ApiResult<ChatSessionSummary>> create() => creation.future;
}

class _AppChat extends _QuietMessages {
  final read = Completer<void>();
  int reads = 0;
  int greeted = 0;

  @override
  Future refreshMessages({bool dropdownSelected = false}) {
    reads++;
    return read.future;
  }

  @override
  Future<void> sendInitialAppMessage(App? app) async => greeted++;
}

App _chatApp() => App(
      id: 'coach',
      name: 'Coach',
      author: 'author',
      description: '',
      image: '',
      capabilities: {'chat'},
      status: 'approved',
      category: 'other',
      approved: true,
      ratingCount: 0,
      enabled: true,
      deleted: false,
      isPaid: false,
      isUserPaid: false,
    );

class _QuietMessages extends MessageProvider {
  _QuietMessages([ChatSessionsApi? sessions]) : super(sessionsApi: sessions ?? _Sessions());

  @override
  Future<void> fetchChatApps() async {}

  @override
  Future refreshMessages({bool dropdownSelected = false}) async {}
}

ServerMessage _aiMessage(String text) {
  return ServerMessage(
      'reply-$text', DateTime.utc(2026, 10, 29), text, MessageSender.ai, MessageType.text, null, false, [], [], []);
}

final class _EnvFields implements EnvFields {
  const _EnvFields();

  @override
  String? get apiBaseUrl => 'http://127.0.0.1:9/';

  @override
  String? get googleClientId => null;

  @override
  String? get googleClientSecret => null;

  @override
  String? get intercomAppId => null;

  @override
  String? get intercomIOSApiKey => null;

  @override
  String? get intercomAndroidApiKey => null;

  @override
  String? get posthogApiKey => null;

  @override
  bool? get useAuthCustomToken => false;

  @override
  bool? get useWebAuth => false;
}

/// Typed chat input must survive app close/kill: the composer draft is
/// persisted and restored on open, and the persisted copy is cleared only
/// after a send is accepted — a failed or refused send keeps it.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUpAll(() {
    Env.init(const _EnvFields());
  });

  setUp(() async {
    VisibilityDetectorController.instance.updateInterval = Duration.zero;
    SharedPreferences.setMockInitialValues({'uid': 'first'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  Future<void> mountChat(WidgetTester tester, MessageProvider provider) async {
    await tester.pumpWidget(MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      builder: (context, child) {
        return MediaQuery(
          data: MediaQuery.of(context).copyWith(disableAnimations: true),
          child: child!,
        );
      },
      home: MultiProvider(
        providers: [
          ChangeNotifierProvider<MessageProvider>.value(value: provider),
          ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
          ChangeNotifierProvider(create: (_) => HomeProvider()),
          ChangeNotifierProvider(create: (_) => VoiceRecorderProvider()),
          ChangeNotifierProvider(create: (_) => AppProvider()),
          ChangeNotifierProvider(
            create: (_) => IntegrationProvider(
              fetchStatus: (_) async => null,
              saveStatus: (_, __) async => false,
              deleteStatus: (_) async => false,
              persistPref: (_, __) async {},
            ),
          ),
        ],
        child: const ChatPage(),
      ),
    ));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
  }

  Future<void> sendText(WidgetTester tester, String text) async {
    await tester.enterText(find.byType(TextField), text);
    await tester.pump(const Duration(milliseconds: 400));
    await tester.tap(find.byKey(const ValueKey('omi.chat.send')));
    await tester.pump();
    await tester.pump(const Duration(seconds: 2));
  }

  testWidgets('a persisted draft is restored when chat opens', (tester) async {
    SharedPreferencesUtil().chatMessageDraft = 'half-written question';
    final provider = _QuietMessages();
    addTearDown(provider.dispose);

    await mountChat(tester, provider);

    expect(find.text('half-written question'), findsOneWidget);
  });

  testWidgets('an empty persisted draft does not resurrect stale text', (tester) async {
    final provider = _QuietMessages();
    addTearDown(provider.dispose);

    await mountChat(tester, provider);

    expect(SharedPreferencesUtil().chatMessageDraft, '');
  });

  testWidgets('a failed send keeps the persisted draft for restore', (tester) async {
    final provider = _QuietMessages()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        throw const ChatStreamException(ChatStreamFailureClass.offline);
      };
    addTearDown(provider.dispose);

    await mountChat(tester, provider);
    await sendText(tester, 'please do not lose this');

    expect(SharedPreferencesUtil().chatMessageDraft, 'please do not lose this',
        reason: 'a failed send must keep the draft restorable');
  });

  testWidgets('a draft is not saved for the account that signed in before the chat closed', (tester) async {
    final preferences = SharedPreferencesUtil()..uid = 'first';
    final provider = _QuietMessages();
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    await tester.enterText(find.byType(TextField), 'half-written question');

    preferences.uid = 'second';
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pumpWidget(const SizedBox());
    expect(preferences.chatMessageDraft, '');
  });

  testWidgets('a draft saved after its sign-in ended is not there for the next account', (tester) async {
    final preferences = SharedPreferencesUtil()..uid = 'first';
    final provider = _QuietMessages();
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    await tester.enterText(find.byType(TextField), 'half-written question');
    preferences.clearAccountDisplayData('first');
    await tester.pumpWidget(const SizedBox());
    expect(preferences.chatMessageDraft, 'half-written question');
    preferences.uid = 'second';
    expect(preferences.chatMessageDraft, '');
  });

  for (final (name, end) in <(String, Future<void> Function(SharedPreferencesUtil))>[
    ('its session expired', (preferences) async => preferences.clearUserDisplayCache()),
    ('another account signed in', (preferences) async => preferences.uid = 'second'),
    ('it signed out', (preferences) => preferences.clear()),
  ]) {
    testWidgets('a message still being sent when $name is no draft for the next account', (tester) async {
      final preferences = SharedPreferencesUtil()..uid = 'first';
      final cut = Completer<void>();
      final provider = _QuietMessages()
        ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
          await cut.future;
          throw const ChatStreamException(ChatStreamFailureClass.offline);
        };
      addTearDown(provider.dispose);
      await mountChat(tester, provider);
      await sendText(tester, 'only for the first account');
      await tester.runAsync(() => end(preferences));
      cut.complete();
      await tester.pump(const Duration(seconds: 2));
      preferences.uid = 'second';
      expect(preferences.chatMessageDraft, '');
    });
  }

  for (final after in [0, 500]) {
    testWidgets('a message cut off after $after ms by an expired session is there when the same person is back',
        (tester) async {
      final preferences = SharedPreferencesUtil()..uid = 'first';
      final provider = _QuietMessages()
        ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
          await Future<void>.delayed(Duration(milliseconds: after));
          preferences.clearUserDisplayCache();
          throw const ChatStreamException(ChatStreamFailureClass.offline);
        };
      addTearDown(provider.dispose);
      await mountChat(tester, provider);
      await sendText(tester, 'please do not lose this');
      preferences.uid = 'first';
      expect(preferences.chatMessageDraft, 'please do not lose this');
    });
  }

  for (final (name, before, after)
      in <(String, Future<void> Function(WidgetTester), Future<void> Function(WidgetTester))>[
    ('chat closed first', (tester) => tester.pumpWidget(const SizedBox()), (tester) async {}),
    ('chat closed later', (tester) async {}, (tester) => tester.pumpWidget(const SizedBox())),
    (
      'something newer typed and removed',
      (tester) async {
        for (final typed in ['newer', '']) {
          await tester.enterText(find.byType(TextField), typed);
          await tester.pump(const Duration(milliseconds: 400));
        }
      },
      (tester) async {}
    ),
  ]) {
    testWidgets('a message waiting for its reply when the session ends is kept, $name', (tester) async {
      final preferences = SharedPreferencesUtil();
      final cut = Completer<void>();
      final provider = _QuietMessages()
        ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
          await cut.future;
          throw const ChatStreamException(ChatStreamFailureClass.offline);
        };
      addTearDown(provider.dispose);
      await mountChat(tester, provider);
      await sendText(tester, 'please do not lose this');
      await before(tester);
      preferences.clearUserDisplayCache();
      await after(tester);
      cut.complete();
      await tester.pump(const Duration(seconds: 1));
      preferences.uid = 'first';
      expect(preferences.chatMessageDraft, 'please do not lose this');
    });
  }

  testWidgets('a message that replaces a running reply is kept when the session ends', (tester) async {
    final preferences = SharedPreferencesUtil();
    final cut = Completer<void>();
    final sent = <String>[];
    final provider = _QuietMessages()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        sent.add(text);
        await cut.future;
        throw const ChatStreamException(ChatStreamFailureClass.offline);
      };
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    await sendText(tester, 'first question');
    await sendText(tester, 'second question');
    expect(sent, ['first question', 'second question']);
    preferences.clearUserDisplayCache();
    cut.complete();
    await tester.pump(const Duration(seconds: 1));
    preferences.uid = 'first';
    expect(preferences.chatMessageDraft, 'second question');
  });

  for (final (name, back, offered) in [
    ('offered when the same person is back', 'first', 'please do not lose this'),
    ('no draft for another account', 'second', ''),
  ]) {
    testWidgets('a message still being sent after its session ended is $name', (tester) async {
      final preferences = SharedPreferencesUtil();
      final cut = Completer<void>();
      final provider = _QuietMessages()
        ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
          await cut.future;
          throw const ChatStreamException(ChatStreamFailureClass.offline);
        };
      addTearDown(provider.dispose);
      await mountChat(tester, provider);
      await sendText(tester, 'please do not lose this');
      preferences.clearUserDisplayCache();
      provider.clearUserData();
      await tester.pumpWidget(const SizedBox());
      preferences.uid = back;
      await mountChat(tester, provider);
      expect(tester.widget<TextField>(find.byType(TextField)).controller!.text, offered);
      cut.complete();
      await tester.pump(const Duration(seconds: 1));
      await tester.pumpWidget(const SizedBox());
      expect(preferences.chatMessageDraft, offered);
    });
  }

  testWidgets('words typed just before the session expires are kept for the same person', (tester) async {
    final preferences = SharedPreferencesUtil();
    final provider = _QuietMessages();
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    await tester.enterText(find.byType(TextField), 'one two');
    await tester.pump(const Duration(milliseconds: 200));
    await tester.enterText(find.byType(TextField), 'one two three');
    await tester.pump(const Duration(milliseconds: 200));
    preferences.clearUserDisplayCache();
    provider.clearUserData();
    await tester.pumpWidget(const SizedBox());
    preferences.uid = 'first';
    expect(preferences.chatMessageDraft, 'one two three');
  });

  for (final reopened in [false, true]) {
    testWidgets('a message still being sent is kept when the account leaves first, chat opened again: $reopened',
        (tester) async {
      final preferences = SharedPreferencesUtil();
      final cut = Completer<void>();
      final provider = _QuietMessages()
        ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
          await cut.future;
          throw const ChatStreamException(ChatStreamFailureClass.offline);
        };
      addTearDown(provider.dispose);
      await mountChat(tester, provider);
      await sendText(tester, 'please do not lose this');
      if (reopened) {
        await tester.pumpWidget(const SizedBox());
        await mountChat(tester, provider);
      }
      provider.clearUserData(); // the saved account is still there
      await tester.pumpWidget(const SizedBox());
      preferences.uid = 'first';
      await mountChat(tester, provider);
      expect(tester.widget<TextField>(find.byType(TextField)).controller!.text, 'please do not lose this');
      cut.complete();
      await tester.pump(const Duration(seconds: 1));
    });
  }

  testWidgets('chat opened by the next account before the switch is finished saves no draft of the last one',
      (tester) async {
    final preferences = SharedPreferencesUtil();
    final cut = Completer<void>();
    final provider = _QuietMessages()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        await cut.future;
        throw const ChatStreamException(ChatStreamFailureClass.offline);
      };
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    await sendText(tester, 'only for the first account');
    await tester.pumpWidget(const SizedBox());
    preferences.uid = 'second';
    await mountChat(tester, provider);
    await tester.pumpWidget(const SizedBox());
    expect(preferences.chatMessageDraft, '');
    cut.complete();
    await tester.pump(const Duration(seconds: 1));
  });

  testWidgets('a message that replaces a reply asked for in an earlier chat page is kept when chat closes',
      (tester) async {
    final preferences = SharedPreferencesUtil();
    final cut = Completer<void>();
    final provider = _QuietMessages()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        await cut.future;
        throw const ChatStreamException(ChatStreamFailureClass.offline);
      };
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    await sendText(tester, 'first question');
    await tester.pumpWidget(const SizedBox());
    await mountChat(tester, provider);
    await sendText(tester, 'second question');
    await tester.pumpWidget(const SizedBox());
    expect(preferences.chatMessageDraft, 'second question');
    cut.complete();
    await tester.pump(const Duration(seconds: 1));
  });

  testWidgets('chat opened again during a reply does not offer the sent message as a draft', (tester) async {
    final preferences = SharedPreferencesUtil();
    final finish = Completer<void>();
    final provider = _QuietMessages()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        await finish.future;
        yield ServerMessageChunk('reply', '', MessageChunkType.done, message: _aiMessage('Received'));
      };
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    await sendText(tester, 'already sent');
    await tester.pumpWidget(const SizedBox());
    await mountChat(tester, provider);
    expect(tester.widget<TextField>(find.byType(TextField)).controller!.text, isEmpty);
    finish.complete();
    await tester.pump(const Duration(seconds: 2));
    expect(preferences.chatMessageDraft, '');
    await tester.pumpWidget(const SizedBox());
    expect(preferences.chatMessageDraft, '');
  });

  testWidgets('a chat opened with no account saved shows no draft and saves none', (tester) async {
    final preferences = SharedPreferencesUtil()
      ..chatMessageDraft = 'waits for the first account'
      ..clearUserDisplayCache();
    final provider = _QuietMessages();
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    expect(find.text('waits for the first account'), findsNothing);
    await tester.enterText(find.byType(TextField).first, 'typed by nobody');
    await tester.pump(const Duration(seconds: 1));
    expect(preferences.chatMessageDraft, 'waits for the first account');
    for (final failed in [true, false]) {
      provider.replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        if (failed) throw const ChatStreamException(ChatStreamFailureClass.offline);
        yield ServerMessageChunk('reply', '', MessageChunkType.done, message: _aiMessage('hello'));
      };
      await sendText(tester, 'sent by nobody');
      expect(preferences.chatMessageDraft, 'waits for the first account', reason: 'failed: $failed');
    }
  });

  for (final signedIn in [true, false]) {
    testWidgets('a voice note that waited is offered when its owner opens chat, signed in: $signedIn', (tester) async {
      final note = File('${Directory.systemTemp.createTempSync('omi-voice-note').path}/note.wav')
        ..writeAsBytesSync([1]);
      addTearDown(() => note.parent.deleteSync(recursive: true));
      final preferences = SharedPreferencesUtil();
      await preferences.saveString('voice_recorder_pending_wav_path', note.path);
      if (!signedIn) preferences.clearUserDisplayCache();
      final provider = _QuietMessages();
      addTearDown(provider.dispose);
      await mountChat(tester, provider);
      final recorder = tester.element(find.byType(ChatPage)).read<VoiceRecorderProvider>();
      expect(recorder.hasPendingRecording, signedIn);
    });
  }

  testWidgets('a draft typed just before the chat closes is saved for the same account', (tester) async {
    final preferences = SharedPreferencesUtil()..uid = 'first';
    final provider = _QuietMessages();
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    await tester.enterText(find.byType(TextField), 'half-written question');
    await tester.pumpWidget(const SizedBox());
    expect(preferences.chatMessageDraft, 'half-written question');
  });

  testWidgets('an accepted send clears the persisted draft', (tester) async {
    final provider = _QuietMessages()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        yield ServerMessageChunk(
          'recovered',
          '',
          MessageChunkType.done,
          message: _aiMessage('Received'),
        );
      };
    addTearDown(provider.dispose);

    await mountChat(tester, provider);
    await sendText(tester, 'delivered message');

    expect(SharedPreferencesUtil().chatMessageDraft, '', reason: 'the draft is cleared only after acceptance');
    expect(find.text('delivered message'), findsOneWidget);
  });

  testWidgets('a newer draft typed while the reply streams is never clobbered', (tester) async {
    final replyStarted = Completer<void>();
    final letReplyFinish = Completer<void>();
    final provider = _QuietMessages()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        if (!replyStarted.isCompleted) replyStarted.complete();
        await letReplyFinish.future;
        yield ServerMessageChunk(
          'recovered',
          '',
          MessageChunkType.done,
          message: _aiMessage('Received'),
        );
      };
    addTearDown(provider.dispose);

    await mountChat(tester, provider);
    await tester.enterText(find.byType(TextField), 'first message');
    await tester.pump(const Duration(milliseconds: 400));
    await tester.tap(find.byKey(const ValueKey('omi.chat.send')));
    await tester.pump();
    await replyStarted.future;

    // The user starts a second draft while the first reply is still streaming.
    await tester.enterText(find.byType(TextField), 'second draft');
    await tester.pump(const Duration(milliseconds: 400));
    expect(SharedPreferencesUtil().chatMessageDraft, 'second draft');

    letReplyFinish.complete();
    await tester.pump(const Duration(seconds: 2));

    expect(SharedPreferencesUtil().chatMessageDraft, 'second draft',
        reason: 'the accepted first send must not erase the newer draft');
  });

  testWidgets('a send fired inside the debounce window still flushes its own draft', (tester) async {
    SharedPreferencesUtil().chatMessageDraft = 'old draft';
    final provider = _QuietMessages()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        throw const ChatStreamException(ChatStreamFailureClass.offline);
      };
    addTearDown(provider.dispose);

    await mountChat(tester, provider);
    // Type and send inside the 300ms debounce window, so the periodic save
    // never fires before the send does.
    await tester.enterText(find.byType(TextField), 'new draft');
    await tester.pump(const Duration(milliseconds: 50));
    await tester.tap(find.byKey(const ValueKey('omi.chat.send')));
    await tester.pump(const Duration(seconds: 2));

    expect(SharedPreferencesUtil().chatMessageDraft, 'new draft',
        reason: 'the send flushes its own draft synchronously; a failed send restores it, never the stale one');
  });

  testWidgets('a send cut off by an account change leaves nothing behind', (tester) async {
    final preferences = SharedPreferencesUtil();
    final cut = Completer<void>();
    final provider = _QuietMessages()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        await cut.future;
        throw const ChatStreamException(ChatStreamFailureClass.offline);
      };
    addTearDown(provider.dispose);
    await mountChat(tester, provider);
    await sendText(tester, 'only for the first account');

    provider.clearUserData();
    preferences.chatMessageDraft = '';
    provider.setSendingMessage(true); // the next account is sending
    cut.complete();
    await tester.pump(const Duration(seconds: 2));
    expect(preferences.chatMessageDraft, '');
    expect(provider.sendingMessage, isTrue);
  });

  testWidgets('a second message that waits for the first to stop is not sent after the account changed',
      (tester) async {
    final creation = Completer<ApiResult<ChatSessionSummary>>();
    final sent = <String>[];
    final provider = _QuietMessages(_SlowSessions(creation))
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        sent.add(text);
      };
    addTearDown(provider.dispose);
    provider.startFreshChat();
    await mountChat(tester, provider);
    await sendText(tester, 'one');
    expect(provider.canStopReply, isTrue);
    await sendText(tester, 'two');
    provider.clearUserData();
    creation.complete(ApiSuccess(ChatSessionSummary(id: 'x', title: 'x', updatedAt: DateTime.utc(2026))));
    await tester.pump(const Duration(seconds: 2));
    expect(sent, isEmpty);
    expect(provider.messages, isEmpty);
  });

  testWidgets('a message sent once the same person is back is kept when an earlier one ends late', (tester) async {
    final preferences = SharedPreferencesUtil();
    final creation = Completer<ApiResult<ChatSessionSummary>>();
    final finish = Completer<void>();
    final provider = _QuietMessages(_SlowSessions(creation))
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        await finish.future;
      };
    addTearDown(provider.dispose);
    provider.startFreshChat();
    await mountChat(tester, provider);
    await sendText(tester, 'one');
    preferences.clearUserDisplayCache();
    provider.clearUserData();
    await tester.pumpWidget(const SizedBox());
    preferences
      ..uid = 'first'
      ..chatMessageDraft = '';
    await mountChat(tester, provider);
    await sendText(tester, 'two');
    creation.complete(ApiSuccess(ChatSessionSummary(id: 'x', title: 'x', updatedAt: DateTime.utc(2026))));
    await tester.pump(const Duration(seconds: 1));
    await tester.pumpWidget(const SizedBox());
    expect(preferences.chatMessageDraft, 'two');
    finish.complete();
    await tester.pump(const Duration(seconds: 1));
  });

  for (final (moment, beforeRead) in [('is about to open', true), ('is opening', false)]) {
    testWidgets('an app chosen for the chat does not greet the next account while its chat $moment', (tester) async {
      final provider = _AppChat();
      addTearDown(provider.dispose);
      await mountChat(tester, provider);
      provider.setChatApps([_chatApp()]);
      tester.state<ScaffoldState>(find.byType(Scaffold).first).openEndDrawer();
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      final reads = provider.reads;
      await tester.tap(find.text('Coach'));
      await tester.pump();
      if (beforeRead) provider.clearUserData();
      await tester.pump(const Duration(milliseconds: 200));
      expect(provider.reads - reads, beforeRead ? 0 : 1);
      if (!beforeRead) provider.clearUserData();
      provider.read.complete();
      await tester.pump(const Duration(seconds: 1));
      expect(provider.greeted, 0);
    });
  }
}
