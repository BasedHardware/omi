import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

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
        voiceReplyStreamer: (_, {language, source, questionId, abort}) {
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
      voiceReplyStreamer: (_, {language, source, questionId, abort}) async* {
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

  test('pendant reply cannot append to an explicitly selected past thread', () async {
    final provider = MessageProvider(
      voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
      voiceReplyStreamer: (_, {language, source, questionId, abort}) async* {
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
      voiceReplyStreamer: (_, {language, source, questionId, abort}) => _answeredVoiceQuestion(),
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
      voiceReplyStreamer: (_, {language, source, questionId, abort}) => _answeredVoiceQuestion(),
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
      voiceReplyStreamer: (_, {language, source, questionId, abort}) async* {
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
      voiceReplyStreamer: (_, {language, source, questionId, abort}) {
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
      voiceReplyStreamer: (_, {language, source, questionId, abort}) {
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

  group('a kept question sent again', () {
    ServerMessageChunk error(String code) =>
        ServerMessageChunk('error', 'Server text', MessageChunkType.error, errorCode: code);
    ServerMessageChunk asked() => ServerMessageChunk('question', '', MessageChunkType.message,
        message: _voiceRow('question', MessageSender.human, 'What did I promise Sam?'));

    late List<Stream<ServerMessageChunk> Function()> replies;
    late List<String?> ids;
    late MessageProvider provider;

    setUp(() {
      replies = [];
      ids = [];
      provider = MessageProvider(
        voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
        voiceReplyStreamer: (_, {language, source, questionId, abort}) {
          ids.add(questionId);
          return replies.removeAt(0)();
        },
      );
      addTearDown(provider.dispose);
    });

    Future<VoiceQuestionResult> send([String? questionId = 'kept-question']) =>
        provider.sendVoiceMessageStreamToServer([
          <int>[1]
        ], codec: BleAudioCodec.opus, questionId: questionId);
    List<String> rows() => [for (final row in provider.messages) row.id];

    Stream<ServerMessageChunk> dropped({required bool afterQuestion, String text = ''}) async* {
      if (afterQuestion) yield asked();
      if (text.isNotEmpty) yield ServerMessageChunk('answer', text, MessageChunkType.data);
      throw const SocketException('Connection reset');
    }

    for (final (drop, first) in [
      ('before the question', () => dropped(afterQuestion: false)),
      ('after the question', () => dropped(afterQuestion: true)),
      ('in the middle of the answer', () => dropped(afterQuestion: true, text: 'Call him')),
      ('without an error', () => Stream.fromIterable([asked()])),
    ]) {
      test('shows one question and one answer after a drop $drop', () async {
        replies = [first, first, _answeredVoiceQuestion];
        expect((await send()).failure, VoiceQuestionFailure.unavailable);
        expect((await send()).failure, VoiceQuestionFailure.unavailable);
        expect((await send()).answer, 'Call him on Friday.');
        expect(rows(), ['question', 'answer']);
        expect(provider.messages.any(provider.isReplyFailed), isFalse);
        expect(ids, ['kept-question', 'kept-question', 'kept-question']);
      });
    }

    ServerMessage saved(String id, String text, {bool? answerFailed}) => ServerMessage.fromResponseJson({
          'id': id,
          'created_at': '2026-12-26T12:00:00Z',
          'text': text,
          'sender': 'ai',
          'type': 'text',
          if (answerFailed != null) 'answer_failed': answerFailed,
        });
    Stream<ServerMessageChunk> Function() done(ServerMessage message) => () =>
        Stream.fromIterable([asked(), ServerMessageChunk(message.id, '', MessageChunkType.done, message: message)]);

    // `other-row`: the server could not save its failure reply, so the answer comes under another id.
    for (final failedId in ['answer', 'other-row']) {
      test('is not answered by a reply that only reports a failure ($failedId)', () async {
        replies = [
          done(saved(failedId, 'Something went wrong', answerFailed: true)),
          done(saved('answer', 'Call him on Friday.')),
        ];
        expect((await send()).failure, VoiceQuestionFailure.unanswered);
        expect(provider.messages.map((row) => row.text), ['What did I promise Sam?', 'Something went wrong']);
        expect((await send()).answer, 'Call him on Friday.');
        expect(provider.messages.map((row) => row.text), ['What did I promise Sam?', 'Call him on Friday.']);
      });
    }

    test('nobody keeps ends with the failure reply, as before', () async {
      replies = [done(saved('answer', 'Something went wrong', answerFailed: true))];
      expect((await send(null)).answer, 'Something went wrong');
    });

    test('adds no second row when the chat already loaded the exchange', () async {
      provider.messages = [
        _voiceRow('question', MessageSender.human, 'What did I promise Sam?'),
        _voiceRow('answer', MessageSender.ai, 'Call him on Friday.'),
        _voiceRow('later', MessageSender.human, 'Thanks'),
      ];
      replies = [_answeredVoiceQuestion];
      expect((await send()).answer, 'Call him on Friday.');
      expect(rows(), ['question', 'answer', 'later']);
    });

    test('is kept without a failure on screen while the server still answers it', () async {
      replies = [() => Stream.value(error('question_in_progress'))];
      expect((await send()).failure, VoiceQuestionFailure.busy);
      expect(provider.messages, isEmpty);
      expect(provider.showTypingIndicator, isFalse);
    });

    test('leaves nothing in the chat once its owner deleted it', () async {
      replies = [
        () => Stream.fromIterable([asked(), error('question_deleted')])
      ];
      expect((await send()).failure, VoiceQuestionFailure.closed);
      expect(provider.messages, isEmpty);
    });

    test('is closed with a visible failure when the server gave up on it', () async {
      replies = [() => Stream.value(error('question_failed'))];
      expect((await send()).failure, VoiceQuestionFailure.closed);
      expect(provider.isReplyFailed(provider.messages.single), isTrue);
    });

    test('reaches the server at the monthly limit, a new question does not', () async {
      provider.applyChatAtCap(ChatAtCap(
          title: 'Paused',
          body: 'Budget used',
          resetLine: 'Soon',
          resetAt: DateTime.now().millisecondsSinceEpoch ~/ 1000 + 3600));
      replies = [_answeredVoiceQuestion];
      expect((await send(null)).failure, VoiceQuestionFailure.quota);
      expect(ids, isEmpty);
      expect((await send()).answer, 'Call him on Friday.');
    });

    test('a question nobody keeps still gets its own id', () async {
      replies = [_answeredVoiceQuestion, _answeredVoiceQuestion];
      await send(null);
      await send(null);
      expect(ids.toSet(), hasLength(2));
      expect(ids, everyElement(isNotNull));
    });
  });
}
