import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/streaming_error.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/plan_storefront.dart';
import 'package:omi/models/voice_question_result.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/app_channel.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

ServerMessage _voiceRow(String id, MessageSender sender, String text) =>
    ServerMessage(id, DateTime.now(), text, sender, MessageType.text, null, false, [], [], []);

/// What `/v2/voice-messages` streams for an answered pendant question: the transcribed
/// question, the answer text, then the saved answer.
Stream<ServerMessageChunk> _answeredVoiceQuestion() async* {
  yield ServerMessageChunk('question', '', MessageChunkType.message,
      message: _voiceRow('question', MessageSender.human, 'What did I promise Sam?'));
  yield ServerMessageChunk('answer', 'Call him on Friday.', MessageChunkType.data);
  yield ServerMessageChunk('answer', '', MessageChunkType.done,
      message: _voiceRow('answer', MessageSender.ai, 'Call him on Friday.'));
}

class _TestEnvFields implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => null;
  @override
  String? get intercomAppId => null;
  @override
  String? get intercomIOSApiKey => null;
  @override
  String? get intercomAndroidApiKey => null;
  @override
  String? get googleClientId => null;
  @override
  String? get googleClientSecret => null;
  @override
  bool? get useWebAuth => false;
  @override
  bool? get useAuthCustomToken => false;
}

class _Firebase implements AuthTokenGateway {
  _Firebase(this.uid);
  String? uid;

  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUpAll(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('dev.fluttercommunity.plus/package_info'),
      (call) async => {'appName': 'omi', 'packageName': 'com.omi.test', 'version': '0.0.0', 'buildNumber': '1'},
    );
    try {
      Env.init(_TestEnvFields());
    } catch (_) {
      // Env is a late final singleton and may already be initialized in this isolate.
    }
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'deviceIdHash': 'test-device-hash'});
    await SharedPreferencesUtil.init();
    await PlatformManager.initializeServices();
  });

  for (final changed in ['the saved account', 'the Firebase account']) {
    test('a question is not sent once $changed is another one', () async {
      SharedPreferencesUtil().uid = 'owner';
      final firebase = _Firebase('owner');
      AuthService.installLocalHarnessTokenGateway(firebase);
      addTearDown(() => firebase.uid = null);
      final saved = Completer<File>();
      var sends = 0;
      final provider = MessageProvider(
        voiceAudioFileSaver: (_, __, ___) => saved.future,
        voiceReplyStreamer: (_, {language, source, abort, session, onDispatch}) {
          sends++;
          return _answeredVoiceQuestion();
        },
      );
      addTearDown(provider.dispose);
      Future<VoiceQuestionResult> ask() => provider.sendVoiceMessageStreamToServer([
            <int>[1]
          ], codec: BleAudioCodec.opus);

      final asked = ask();
      if (changed == 'the saved account') {
        SharedPreferencesUtil().uid = 'someone-else';
      } else {
        firebase.uid = 'someone-else';
      }
      saved.complete(File('/tmp/unused-voice-question.opus'));
      expect((await asked).failure, VoiceQuestionFailure.unavailable);
      expect(sends, 0);
      expect(provider.messages, isEmpty);

      SharedPreferencesUtil().uid = firebase.uid = 'owner';
      expect((await ask()).answer, 'Call him on Friday.');
      expect(sends, 1);
    });
  }

  test('typed no-speech reply becomes visible and invokes the failure-haptic callback', () async {
    var failureHaptics = 0;
    final provider = MessageProvider(
      voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
      voiceReplyStreamer: (_, {language, source, abort, session, onDispatch}) async* {
        yield ServerMessageChunk(
          'voice-message-id',
          'No speech was detected.',
          MessageChunkType.error,
          errorCode: 'no_speech',
        );
      },
    );

    await provider.sendVoiceMessageStreamToServer(
      [
        <int>[1, 2, 3]
      ],
      codec: BleAudioCodec.opus,
      onNoSpeech: () async => failureHaptics++,
    );

    expect(provider.messages, hasLength(1));
    expect(provider.messages.single.text, "Didn't catch that — try again");
    expect(provider.showTypingIndicator, isFalse);
    expect(failureHaptics, 1);
    provider.dispose();
  });

  group('a question bound to an account', () {
    late _Firebase firebase;
    late AuthSessionSnapshot account;

    void signIn(String uid) {
      firebase.uid = SharedPreferencesUtil().uid = uid;
      AuthService.instance.markAuthenticatedUser(uid);
      account = AuthService.instance.cachedAccountSession!;
    }

    void leave() {
      firebase.uid = null;
      AuthService.instance.handleAuthUserChanged(null);
    }

    setUp(() {
      firebase = _Firebase('account-a');
      AuthService.installLocalHarnessTokenGateway(firebase);
      signIn('account-a');
    });
    tearDown(leave);

    MessageProvider provider(VoiceReplyStreamer streamer, {VoiceAudioFileSaver? saver}) {
      final provider = MessageProvider(
        voiceAudioFileSaver: saver ?? (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
        voiceReplyStreamer: streamer,
      );
      addTearDown(provider.dispose);
      return provider;
    }

    Future<VoiceQuestionResult> send(MessageProvider provider) => provider.sendVoiceMessageStreamToServer([
          <int>[1]
        ], codec: BleAudioCodec.opus, session: account);

    test('is uploaded with that account', () async {
      AuthSessionSnapshot? uploadedAs;
      final chat = provider((_, {language, source, abort, session, onDispatch}) {
        uploadedAs = session;
        return _answeredVoiceQuestion();
      });
      expect((await send(chat)).answer, 'Call him on Friday.');
      expect(uploadedAs, same(account));
    });

    test('is not uploaded when the account leaves while its file is written', () async {
      var uploads = 0;
      final chat = provider((_, {language, source, abort, session, onDispatch}) {
        uploads++;
        return _answeredVoiceQuestion();
      }, saver: (_, __, ___) async {
        leave();
        signIn('account-a'); // the same person, back again: another session
        return File('/tmp/unused-voice-question.opus');
      });
      final asked = account;
      final result = await send(chat);
      expect(account.generation, isNot(asked.generation));
      expect(uploads, 0);
      expect(result.notSent, isTrue);
      expect(chat.messages, isEmpty);
      expect(chat.chatMutationInProgress, isFalse);
    });

    for (final signingOut in [true, false]) {
      test('shows no answer that arrives ${signingOut ? 'while the account is signing out' : 'after a direct change'}',
          () async {
        final reply = StreamController<ServerMessageChunk>();
        final chat = provider((_, {language, source, abort, session, onDispatch}) => reply.stream);
        final result = send(chat);
        await pumpEventQueue();
        if (!signingOut) signIn('account-b');
        chat.clearUserData(ownerUid: 'account-a');
        final next = ServerMessage.empty()..text = 'Next account';
        chat.messages = [next];
        await reply.addStream(_answeredVoiceQuestion()).timeout(const Duration(seconds: 1), onTimeout: () {});
        expect((await result).answer, isNull);
        expect(chat.messages, [next]);

        // One more: refused for the account that is leaving, sent for the one that arrived.
        final uploads = provider((_, {language, source, abort, session, onDispatch}) => _answeredVoiceQuestion())
          ..clearUserData(ownerUid: 'account-a');
        expect((await send(uploads)).answer, signingOut ? isNull : 'Call him on Friday.');
      });
    }

    test('is stopped when its account leaves, and the request still says whether it was sent', () async {
      for (final notSent in [true, false]) {
        signIn('account-a');
        final chat = provider((_, {language, source, abort, session, onDispatch}) async* {
          await abort;
          throw ChatStreamException(ChatStreamFailureClass.notSignedIn, notSent: notSent);
        });
        final result = send(chat);
        await pumpEventQueue();
        leave();
        expect((await result.timeout(const Duration(seconds: 1))).notSent, notSent);
        expect(chat.messages, isEmpty);
      }
    });

    test('says whether a failed upload may have reached the server', () async {
      for (final notSent in [true, false]) {
        final chat = provider((_, {language, source, abort, session, onDispatch}) async* {
          throw ChatStreamException(ChatStreamFailureClass.offline, notSent: notSent);
        });
        expect((await send(chat)).notSent, notSent);
      }
    });
  });

  test('pendant reply cannot append to an explicitly selected past thread', () async {
    final provider = MessageProvider(
      voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
      voiceReplyStreamer: (_, {language, source, abort, session, onDispatch}) async* {
        yield ServerMessageChunk('voice', 'Pendant answer', MessageChunkType.data);
      },
    );
    final prior = ServerMessage.empty()..text = 'Past thread';
    provider.chatSessionId = 'past';
    provider.messages = [prior];
    await provider.sendVoiceMessageStreamToServer([
      <int>[1]
    ], codec: BleAudioCodec.opus);
    expect(provider.messages, [prior]);
    expect(provider.messages.single.text, 'Past thread');
    expect(provider.canSwitchChat, isTrue);
    provider.dispose();
  });

  test('pendant voice turn stays out of an open app thread such as Mentor', () async {
    // A Mentor notification opens chat on app 'mentor'. The voice endpoint has no app field, so
    // the backend saves the pendant question and its answer to the main Omi chat instead.
    final appProvider = AppProvider();
    addTearDown(appProvider.dispose);
    appProvider.setSelectedChatAppId('mentor');
    final provider = MessageProvider(
      voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
      voiceReplyStreamer: (_, {language, source, abort, session, onDispatch}) => _answeredVoiceQuestion(),
    );
    addTearDown(provider.dispose);
    provider.updateAppProvider(appProvider);
    final mentorTip = ServerMessage.empty(appId: 'mentor')..text = 'Mentor tip';
    provider.messages = [mentorTip];

    await provider.sendVoiceMessageStreamToServer([
      <int>[1]
    ], codec: BleAudioCodec.opus);

    expect(provider.messages, [mentorTip]);
    expect(provider.showTypingIndicator, isFalse);
    expect(provider.canSwitchChat, isTrue);
  });

  test('pendant voice turn still lands in the main chat after Omi is picked in the drawer', () async {
    final appProvider = AppProvider();
    addTearDown(appProvider.dispose);
    // The chat drawer's Omi row selects 'no_selected', which is the main chat.
    appProvider.setSelectedChatAppId('no_selected');
    final provider = MessageProvider(
      voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
      voiceReplyStreamer: (_, {language, source, abort, session, onDispatch}) => _answeredVoiceQuestion(),
    );
    addTearDown(provider.dispose);
    provider.updateAppProvider(appProvider);
    final earlier = ServerMessage.empty()..text = 'Earlier answer';
    provider.messages = [earlier];

    await provider.sendVoiceMessageStreamToServer([
      <int>[1]
    ], codec: BleAudioCodec.opus);

    expect(
      provider.messages.map((m) => m.text).toList(),
      ['Earlier answer', 'What did I promise Sam?', 'Call him on Friday.'],
    );
  });

  test('a question sent to the Lead Agent leaves the question alone and succeeds', () async {
    String? sentSource;
    var firstChunks = 0;
    final provider = MessageProvider(
      voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
      voiceReplyStreamer: (_, {language, source, abort, session, onDispatch}) async* {
        sentSource = source;
        yield ServerMessageChunk('question', '', MessageChunkType.message,
            message: _voiceRow('question', MessageSender.human, 'Book the flight')..routedToAgentName = 'OpenClaw');
        yield ServerMessageChunk('question', 'OpenClaw', MessageChunkType.routedToAgent);
      },
    );
    addTearDown(provider.dispose);

    final result = await provider.sendVoiceMessageStreamToServer(
      [
        <int>[1]
      ],
      codec: BleAudioCodec.opus,
      source: 'pendant',
      onFirstChunkRecived: () => firstChunks++,
    );

    expect(sentSource, 'pendant');
    expect(result.routedToAgent, isTrue);
    expect(result.failure, isNull);
    expect(result.question, 'Book the flight');
    expect(firstChunks, 0, reason: 'capture confirms the routed result, so a reply buzz would blur it');
    expect(provider.messages.map((m) => m.text), ['Book the flight'], reason: 'no empty or failed Omi reply');
    expect(provider.showTypingIndicator, isFalse);
  });

  test('a chat cap does not stop a pendant question for the Lead Agent', () async {
    SharedPreferencesUtil().uid = 'u1';
    LeadAgentState.instance = LeadAgentState(channel: () => AppChannel.beta, load: () async => null);
    addTearDown(() => LeadAgentState.instance = LeadAgentState());
    LeadAgentState.instance.record('key', uid: 'u1');
    var streamCalls = 0;
    final provider = MessageProvider(
      voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
      voiceReplyStreamer: (_, {language, source, abort, session, onDispatch}) {
        streamCalls++;
        return Stream.value(ServerMessageChunk('question', 'OpenClaw', MessageChunkType.routedToAgent));
      },
    );
    addTearDown(provider.dispose);
    provider.applyChatAtCap(ChatAtCap(
        title: 'Paused',
        body: 'Budget used',
        resetLine: 'Soon',
        resetAt: DateTime.now().millisecondsSinceEpoch ~/ 1000 + 3600));

    Future<VoiceQuestionResult> send(String? source) => provider.sendVoiceMessageStreamToServer([
          <int>[1]
        ], codec: BleAudioCodec.opus, source: source);

    expect((await send(null)).failure, VoiceQuestionFailure.quota);
    expect((await send('pendant')).routedToAgent, isTrue);
    expect(streamCalls, 1);
  });

  test('voice reply timeout clears the re-entry guard for the next question', () async {
    var streamCalls = 0;
    final stalled = StreamController<ServerMessageChunk>();
    final provider = MessageProvider(
      voiceReplyTimeout: const Duration(milliseconds: 10),
      voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
      voiceReplyStreamer: (_, {language, source, abort, session, onDispatch}) {
        streamCalls++;
        if (streamCalls == 1) return stalled.stream;
        return Stream.value(ServerMessageChunk('reply', 'Done.', MessageChunkType.data));
      },
    );

    await provider.sendVoiceMessageStreamToServer([
      <int>[1]
    ], codec: BleAudioCodec.opus);
    await provider.sendVoiceMessageStreamToServer([
      <int>[2]
    ], codec: BleAudioCodec.opus);

    expect(streamCalls, 2);
    expect(provider.showTypingIndicator, isFalse);
    await stalled.close();
    provider.dispose();
  });
}
