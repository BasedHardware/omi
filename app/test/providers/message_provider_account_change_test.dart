// Owns one rule: chat work started for an account ends with it.

import 'dart:async';
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/chat_sessions.dart';
import 'package:omi/backend/http/api/messages.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/chat_session.dart';
import 'package:omi/backend/schema/gen/apps_wire.g.dart' as wire;
import 'package:omi/backend/schema/message.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/voice_question_result.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/chat_video_sampler.dart';
import 'package:omi/services/voice_playback/omi_voice_playback_service.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/platform/platform_manager.dart';

ServerMessage _row(String id, {MessageSender sender = MessageSender.human}) =>
    ServerMessage(id, DateTime.utc(2026), id, sender, MessageType.text, null, false, [], [], []);

ServerMessageChunk _done(String id) =>
    ServerMessageChunk(id, '', MessageChunkType.done, message: _row(id, sender: MessageSender.ai));

class _Sessions extends ChatSessionsApi {
  final deletion = Completer<ApiResult<void>>();

  @override
  Future<ApiResult<void>> delete(String id) => deletion.future;

  final creations = <Completer<ApiResult<ChatSessionSummary>>>[];

  @override
  Future<ApiResult<ChatSessionSummary>> create() {
    creations.add(Completer());
    return creations.last.future;
  }

  @override
  Future<ApiResult<List<ServerMessage>>> messages(String id, {int offset = 0, int limit = 100}) async =>
      ApiSuccess([_row('first')]);

  @override
  Future<ApiResult<String>> title(String id, List<ServerMessage> messages) async => const ApiSuccess('Title');
}

/// A full page of history with one row the app could not read, and older pages that never answer.
class _Pages extends _Sessions {
  @override
  Future<ApiResult<List<ServerMessage>>> messages(String id, {int offset = 0, int limit = 100}) => offset > 0
      ? Completer<ApiResult<List<ServerMessage>>>().future
      : Future.value(ApiSuccess([for (var i = 0; i < 99; i++) _row('$i')], rejectedRows: 1));
}

ApiSuccess<ChatSessionSummary> _created(String id) =>
    ApiSuccess(ChatSessionSummary(id: id, title: id, updatedAt: DateTime.utc(2026)));

class _Env implements EnvFields {
  @override
  String apiBaseUrl = '';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

final class _Account implements AuthTokenGateway {
  @override
  AuthUserSnapshot get currentUser => const AuthUserSnapshot(uid: 'first');

  @override
  Future<RefreshedAuthToken?> forceRefresh() async =>
      RefreshedAuthToken(token: 'token', expirationTime: DateTime.now().add(const Duration(hours: 1)));

  @override
  Future<void> signOut() async {}
}

class _Greetings extends MessageProvider {
  _Greetings() : super(sessionsApi: _Sessions());

  int greeted = 0;

  @override
  Future<void> sendInitialAppMessage(App? app) async => greeted++;
}

class _Picker extends FilePicker {
  final picked = Completer<FilePickerResult?>();

  @override
  Future<FilePickerResult?> pickFiles({
    String? dialogTitle,
    String? initialDirectory,
    FileType type = FileType.any,
    List<String>? allowedExtensions,
    Function(FilePickerStatus)? onFileLoading,
    bool allowCompression = true,
    int compressionQuality = 30,
    bool allowMultiple = false,
    bool withData = false,
    bool withReadStream = false,
    bool lockParentWindow = false,
    bool readSequential = false,
  }) =>
      picked.future;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final env = _Env();

  setUpAll(() => Env.init(env));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  MessageProvider chat({
    ChatSessionsApi? sessions,
    VoiceReplyStreamer? voice,
    VoiceAudioFileSaver? save,
    ChatFilesUploader? upload,
  }) {
    final provider = MessageProvider(
      sessionsApi: sessions ?? _Sessions(),
      voiceReplyStreamer: voice,
      voiceAudioFileSaver: save ?? (_, __, ___) async => File('question.wav'),
      filesUploader: upload,
    );
    addTearDown(provider.dispose);
    return provider;
  }

  test('a history read that lands late is neither shown nor saved', () async {
    final answer = Completer<List<ServerMessage>>();
    final provider = chat()..legacyMessagesLoader = ({appId, dropdownSelected = false}) => answer.future;
    final read = provider.refreshMessages();

    provider.clearUserData();
    expect(provider.isLoadingMessages, isFalse);
    answer.complete([_row('first')]);
    await read;

    expect(provider.messages, isEmpty);
    expect(SharedPreferencesUtil().cachedMessages, isEmpty);
  });

  test('a history read that starts while the account is leaving is neither shown nor saved', () async {
    SharedPreferencesUtil().uid = 'first';
    final answer = Completer<List<ServerMessage>>();
    final provider = chat()..legacyMessagesLoader = ({appId, dropdownSelected = false}) => answer.future;
    provider.clearUserData(); // signing out clears the chat first, the uid after it
    final read = provider.refreshMessages();
    SharedPreferencesUtil().uid = '';
    answer.complete([_row('first')]);
    await read;

    expect(provider.messages, isEmpty);
    expect(provider.isLoadingMessages, isFalse);
    expect(SharedPreferencesUtil().cachedMessages, isEmpty);
  });

  test('a new chat, and a switch between chats, do not carry over', () async {
    final provider = chat()
      ..legacyMessagesLoader = (({appId, dropdownSelected = false}) => Completer<List<ServerMessage>>().future)
      ..startFreshChat();
    provider.clearUserData();
    expect(provider.isFreshChat, isFalse);
    unawaited(provider.refreshMessages(dropdownSelected: true));
    expect(provider.isSwitchingChatApp, isTrue);
    provider.clearUserData();
    expect(provider.isSwitchingChatApp, isFalse);
  });

  test('a chat deleted late does not free the one the next account is clearing', () async {
    final sessions = _Sessions();
    final provider = chat(sessions: sessions);
    final deleting = provider.deleteChatSession('first');
    provider
      ..clearUserData()
      ..setClearingChat(true);
    sessions.deletion.complete(const ApiSuccess(null));
    expect(await deleting, isFalse);
    expect(provider.isClearingChat, isTrue);
  });

  test('an app does not greet the next account', () async {
    final history = Completer<List<ServerMessage>>();
    final provider = _Greetings()..legacyMessagesLoader = ({appId, dropdownSelected = false}) => history.future;
    addTearDown(provider.dispose);
    final opening = provider.loadAppChat(() async => null);
    provider.clearUserData();
    history.complete([_row('first')]);
    expect(await opening, isFalse);
    expect(provider.greeted, 0);

    provider.legacyMessagesLoader = ({appId, dropdownSelected = false}) async => [];
    expect(await provider.loadAppChat(() async => null), isTrue);
    expect(provider.greeted, 1);
  });

  test('the open chat is closed, so the next message does not go to it', () async {
    final provider = chat();
    await provider.openChatSession(ChatSessionSummary(id: 'thread', title: 'Thread', updatedAt: DateTime.utc(2026)));
    provider.clearUserData();
    expect(provider.chatSessionId, isNull);
    expect(provider.messages, isEmpty);
  });

  test('a typed reply ends, and its last words do not replace a row of the next chat', () async {
    final finish = Completer<void>();
    final provider = chat()
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        if (text == 'second') {
          yield ServerMessageChunk('r', 'thinking', MessageChunkType.think);
          await Completer<void>().future;
        }
        yield ServerMessageChunk('r', 'Some words', MessageChunkType.data);
        await Future<void>.delayed(const Duration(milliseconds: 150));
        yield ServerMessageChunk('r', 'thinking', MessageChunkType.think);
        await finish.future;
        yield _done('first reply');
      };
    provider.setSendingMessage(true);
    final first = provider.sendMessageStreamToServer('first');
    await Future<void>.delayed(const Duration(milliseconds: 300));
    expect(provider.agentThinkingAfterText, isTrue);

    provider.clearUserData();
    expect(provider.agentThinkingAfterText, isFalse);
    expect(provider.canStopReply, isFalse);
    expect(provider.chatMutationInProgress, isFalse, reason: 'the next account can write at once');
    provider.addMessage(_row('second'));
    provider.setSendingMessage(true);
    unawaited(provider.sendMessageStreamToServer('second'));
    await pumpEventQueue();
    finish.complete();
    await first;
    await pumpEventQueue();

    expect(provider.messages.first.id, 'second');
    expect(provider.messages, hasLength(2));
    expect(provider.sendingMessage, isTrue, reason: 'the reply that is running belongs to the second account');
    expect(provider.showTypingIndicator, isTrue);
    expect(provider.canStopReply, isTrue);
  });

  test('a message still waiting for its chat to be created is not sent', () async {
    final sessions = _Sessions();
    final sent = <String>[];
    final provider = chat(sessions: sessions)
      ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
        sent.add(text);
      };
    provider.startFreshChat();
    final first = provider.sendMessageStreamToServer('first');
    await pumpEventQueue();

    provider.clearUserData();
    provider.setShowTypingIndicator(true);
    sessions.creations.single.complete(_created('late'));
    await first;

    expect(sent, isEmpty);
    expect(provider.chatSessionId, isNull);
    expect(provider.messages, isEmpty);
    expect(provider.showTypingIndicator, isTrue);
  });

  test('a chat still being created for the first account does not free the one the next is creating', () async {
    final sessions = _Sessions();
    final provider = chat(sessions: sessions)..startFreshChat();
    final first = expectLater(provider.prepareChatSession(), throwsStateError);
    provider
      ..clearUserData()
      ..startFreshChat();
    final second = provider.prepareChatSession();
    sessions.creations.first.complete(_created('late'));
    await first;

    expect(provider.canSwitchChat, isFalse, reason: 'the second chat is still being created');
    sessions.creations.last.complete(_created('own'));
    await second;
    expect(provider.chatSessionId, 'own');
  });

  for (final (agent, failure, reason) in const [
    (null, VoiceQuestionFailure.unavailable, 'no answer was kept, so it can be asked again'),
    ('Agent', VoiceQuestionFailure.accountChanged, 'the agent has it, so it is not asked again'),
  ]) {
    test('a voice reply ends, is aborted, and adds nothing to the next chat (agent: $agent)', () async {
      final finish = Completer<void>();
      Future<void>? aborted;
      final provider = chat(voice: (files, {language, source, abort}) async* {
        aborted ??= abort;
        yield ServerMessageChunk('q', '', MessageChunkType.message,
            message: _row('first question')..routedToAgentName = agent);
        await finish.future;
        yield _done('first reply');
      });
      final question = provider.sendVoiceMessageStreamToServer([
        [1]
      ], codec: BleAudioCodec.opus);
      await pumpEventQueue();
      expect(provider.messages.first.id, 'first question');

      provider.clearUserData();
      expect(provider.chatMutationInProgress, isFalse);
      provider.addMessage(_row('second'));
      provider.setShowTypingIndicator(true);
      final result = await question.timeout(const Duration(seconds: 2));
      await aborted!.timeout(const Duration(seconds: 2));
      finish.complete();
      await pumpEventQueue();

      expect(result.failure, failure, reason: reason);
      expect(provider.messages.single.id, 'second');
      expect(provider.showTypingIndicator, isTrue);
    });
  }

  test('a failed reply is forgotten with its chat', () async {
    final provider =
        chat(voice: (files, {language, source, abort}) => Stream.error(const SocketException('no connection')));
    await provider.sendVoiceMessageStreamToServer([
      [1]
    ], codec: BleAudioCodec.opus);
    final reply = provider.messages.last;
    expect(provider.isReplyFailed(reply), isTrue);
    provider.clearUserData();
    expect(provider.isReplyFailed(reply), isFalse);
  });

  test('a voice question nobody answered yet can be asked again', () async {
    final provider = chat(voice: (files, {language, source, abort}) async* {
      await Completer<void>().future;
    });
    final question = provider.sendVoiceMessageStreamToServer([
      [1]
    ], codec: BleAudioCodec.opus);
    await pumpEventQueue();
    provider.clearUserData();
    expect((await question.timeout(const Duration(seconds: 2))).failure, VoiceQuestionFailure.unavailable);
  });

  test('a reply that is let go late does not take the end of the next one with it', () async {
    final held = Completer<void>();
    final aborts = <Future<void>?>[];
    final provider = chat(voice: (files, {language, source, abort}) async* {
      aborts.add(abort);
      if (aborts.length == 1) yield ServerMessageChunk('q', '', MessageChunkType.error, errorCode: 'no_speech');
      await Completer<void>().future;
    });
    const audio = [
      [1]
    ];
    final first =
        provider.sendVoiceMessageStreamToServer(audio, codec: BleAudioCodec.opus, onNoSpeech: () => held.future);
    await pumpEventQueue();
    provider.clearUserData();
    unawaited(provider.sendVoiceMessageStreamToServer(audio, codec: BleAudioCodec.opus));
    await pumpEventQueue();
    held.complete();
    await first;
    provider.clearUserData();
    await aborts[1]!.timeout(const Duration(seconds: 2));
  });

  test('a voice question that was still being saved is not sent', () async {
    final saved = Completer<File>();
    var sends = 0;
    final provider = chat(
      save: (_, __, ___) => saved.future,
      voice: (files, {language, source, abort}) async* {
        sends++;
      },
    );
    final question = provider.sendVoiceMessageStreamToServer([
      [1]
    ], codec: BleAudioCodec.opus);
    provider.clearUserData();
    saved.complete(File('question.wav'));

    expect((await question).failure, VoiceQuestionFailure.unavailable);
    expect(sends, 0);
    expect(provider.messages, isEmpty);
  });

  test('a voice question whose recording fails late does not free the next one', () async {
    final saved = Completer<File>();
    var saves = 0;
    final provider = chat(
      save: (_, __, ___) => saves++ == 0 ? saved.future : Future.value(File('question.wav')),
      voice: (files, {language, source, abort}) async* {
        await Completer<void>().future;
      },
    );
    const audio = [
      [1]
    ];
    final first = provider.sendVoiceMessageStreamToServer(audio, codec: BleAudioCodec.opus);
    provider.clearUserData();
    unawaited(provider.sendVoiceMessageStreamToServer(audio, codec: BleAudioCodec.opus));
    await pumpEventQueue();
    provider.setShowTypingIndicator(false);
    saved.completeError(StateError('disk full'));
    await first;

    expect(provider.chatMutationInProgress, isTrue, reason: 'the second question is still being answered');
  });

  group('while Omi speaks', () {
    final voice = OmiVoicePlaybackService.instance;

    setUp(() {
      voice.debugReset();
      SharedPreferencesUtil().voiceResponseMode = 2;
    });
    tearDown(voice.debugReset);

    VoicePlaybackDebugHooks hooks(
            {Future<void> Function()? probe, Future<void> Function()? play, Future<void> Function()? stop}) =>
        VoicePlaybackDebugHooks(
          initialize: () async {},
          configureSession: () async {},
          setSessionActive: (_) async {},
          probeOutput: () async {
            await probe?.call();
            return const VoicePlaybackOutputSnapshot(
              headphonesConnected: true,
              checkFailed: false,
              route: VoiceReplyPlaybackOutputRoute.bluetooth,
            );
          },
          synthesize: ({required text, voiceId}) async => Uint8List.fromList([1]),
          play: (_) async => await play?.call(),
          stopPlayback: stop ?? () async {},
          delay: (_) async {},
        );

    test('a voice question waiting for the speaker is not sent', () async {
      final speaker = Completer<void>();
      var sends = 0;
      voice.debugHooks = hooks(probe: () => speaker.future);
      final provider = chat(voice: (files, {language, source, abort}) async* {
        sends++;
      });
      final question = provider.sendVoiceMessageStreamToServer([
        [1]
      ], codec: BleAudioCodec.opus, playResponseAudio: true);
      await pumpEventQueue();
      expect(provider.showTypingIndicator, isTrue);

      provider.clearUserData();
      speaker.complete();
      expect((await question).failure, VoiceQuestionFailure.unavailable);
      expect(sends, 0);
      expect(provider.messages, isEmpty);
    });

    test('an answer that has fully arrived stops being spoken', () async {
      final playing = Completer<void>();
      voice.debugHooks = hooks(
          play: () => playing.future,
          stop: () async {
            if (!playing.isCompleted) playing.complete();
          });
      final provider = chat(voice: (files, {language, source, abort}) async* {
        yield ServerMessageChunk('r', '', MessageChunkType.done,
            message: _row('This is a full sentence that Omi reads aloud to the end.', sender: MessageSender.ai));
      });
      await provider.sendVoiceMessageStreamToServer([
        [1]
      ], codec: BleAudioCodec.opus, playResponseAudio: true);
      await pumpEventQueue();
      expect(voice.isSpeaking, isTrue);

      provider.clearUserData();
      await pumpEventQueue();
      expect(voice.isSpeaking, isFalse);
    });

    test('a typed message waiting for Omi to stop is not sent', () async {
      final stopped = Completer<void>();
      final sent = <String>[];
      var speaking = false;
      voice.debugHooks = hooks(stop: () => speaking ? stopped.future : Future.value());
      await voice.beginResponse(messageId: 'answer');
      voice.updateStreamingResponse(
          messageId: 'answer', fullText: 'This is a full sentence that Omi reads aloud to the end.', isFinal: true);
      await pumpEventQueue();
      expect(voice.isSpeaking, isTrue);
      speaking = true;
      final provider = chat()
        ..replyStreamOverride = (text, {appId, filesId, context, chatSessionId}) async* {
          sent.add(text);
        };
      final turn = provider.sendMessageStreamToServer('first');
      await pumpEventQueue();

      provider.clearUserData();
      stopped.complete();
      await turn;
      expect(sent, isEmpty);
      expect(provider.messages, isEmpty);
    });
  });

  test('chat apps that failed, or fail late, do not show their failure to the next account', () async {
    var answer = Completer<void>()..complete();
    final provider = chat();
    provider.chatAppsLoaderOverride = ({offset = 0, limit = 100}) async {
      await answer.future;
      throw const SocketException('offline');
    };
    await provider.fetchChatApps();
    expect(provider.chatAppsProblem, isNotNull);
    provider.clearUserData();
    expect(provider.chatAppsProblem, isNull);

    answer = Completer<void>();
    final loading = provider.fetchChatApps();
    provider.clearUserData();
    answer.complete();
    await loading;
    expect(provider.chatAppsProblem, isNull);
  });

  test('chat apps that load late are not listed, and the next account loads its own', () async {
    final answer = Completer<void>();
    final provider = chat();
    provider.chatAppsLoaderOverride = ({offset = 0, limit = 100}) async {
      await answer.future;
      return ApiSuccess(wire.GeneratedAppSearchResponse(
        data: [
          wire.GeneratedAppCatalogItem.fromJson({
            'id': 'first',
            'name': 'first',
            'capabilities': ['chat'],
          })
        ],
        filters: const wire.GeneratedAppSearchFilters(sort: 'popular'),
        pagination: const wire.GeneratedAppPagination(
            count: 1, hasNext: false, hasPrevious: false, limit: 100, offset: 0, total: 1),
      ));
    };
    final first = provider.fetchChatApps();
    provider.clearUserData();
    expect(provider.isLoadingChatApps, isFalse);

    final own = Completer<void>();
    var ownLoads = 0;
    provider.chatAppsLoaderOverride = ({offset = 0, limit = 100}) async {
      ownLoads++;
      await own.future;
      return const ApiFailure(ApiProblem(ApiProblemKind.server));
    };
    unawaited(provider.fetchChatApps());
    answer.complete();
    await first;

    expect(ownLoads, 1);
    expect(provider.chatApps, isEmpty);
    expect(provider.isLoadingChatApps, isTrue, reason: 'the load that is running belongs to the second account');
    own.complete();
  });

  for (final late in [
    null,
    [MessageFile('first', null, 'first.pdf', 'application/pdf', 'first', DateTime.utc(2026), null)]
  ]) {
    test('an attachment that ${late == null ? 'fails' : 'uploads'} late does not join the next message', () async {
      final uploaded = Completer<List<MessageFile>?>();
      final provider = chat(upload: (files, {appId}) => uploaded.future);
      final adding = provider.addFiles([File('first.pdf')]);
      provider.clearUserData();
      expect(provider.isUploadingFiles, isFalse);
      uploaded.complete(late);
      await adding;

      expect(provider.selectedFiles, isEmpty);
      expect(provider.uploadedFiles, isEmpty);
      expect(provider.uploadingFiles, isEmpty);
    });
  }

  for (final (name, answer, selected, open) in <(String, Object, int, void Function(MessageProvider))>[
    ('a photo taken', 'first.jpg', 0, (provider) => provider.captureImage()),
    ('photos picked', ['first.jpg'], 0, (provider) => provider.selectImage()),
    ('the last photo picked', ['first.jpg'], 3, (provider) => provider.selectImage()),
  ]) {
    test('$name after the account changed is not attached', () async {
      const channel = MethodChannel('plugins.flutter.io/image_picker');
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final picked = Completer<Object>();
      final asked = <String>[];
      messenger.setMockMethodCallHandler(channel, (call) {
        asked.add(call.method);
        return picked.future;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      var uploads = 0;
      final provider = chat(upload: (files, {appId}) async {
        uploads++;
        return null;
      });
      for (var i = 0; i < selected; i++) {
        provider.selectedFiles.add(File('$i.pdf'));
        provider.selectedFileTypes.add('file');
      }
      open(provider);
      await pumpEventQueue();
      expect(asked, hasLength(1));
      provider.clearUserData();
      picked.complete(answer);
      await pumpEventQueue();
      expect(provider.selectedFiles, isEmpty);
      expect(uploads, 0);
    });
  }

  test('nothing of the history being shown is left', () async {
    final sessions = _Pages();
    final provider = chat(sessions: sessions);
    await provider.openChatSession(ChatSessionSummary(id: 'first', title: '', updatedAt: DateTime.utc(2026)));
    expect(provider.hasOlderMessages, isTrue);
    expect(provider.historyProblem, isNotNull);
    unawaited(provider.loadOlderMessages());
    provider
      ..setHasCachedMessages(true)
      ..historyProblem = const ApiProblem(ApiProblemKind.decode)
      ..markPendingAppSwitch()
      ..clearUserData();
    expect(provider.hasOlderMessages, isFalse);
    expect(provider.loadingOlderMessages, isFalse);
    expect(provider.hasCachedMessages, isFalse);
    expect(provider.historyProblem, isNull);
    provider.setLoadingMessages(true);
    expect(provider.isSwitchingChatApp, isFalse);
  });

  test('a history read keeps its answer when a sign-out failed', () async {
    SharedPreferencesUtil().uid = '';
    final read = Completer<List<ServerMessage>>();
    final provider = chat()..legacyMessagesLoader = ({appId, dropdownSelected = false}) => read.future;
    final reading = provider.refreshMessages();
    SharedPreferencesUtil().uid = 'first';
    read.complete([_row('first')]);
    await reading;
    expect(provider.messages.single.id, 'first');
  });

  test('a history read is not kept on the phone while nobody is signed in', () async {
    final provider = chat()..legacyMessagesLoader = ({appId, dropdownSelected = false}) async => [_row('first')];
    await provider.refreshMessages();
    expect(SharedPreferencesUtil().cachedMessages, isEmpty);
    SharedPreferencesUtil().uid = 'first';
    await provider.refreshMessages();
    expect(SharedPreferencesUtil().cachedMessages.single.id, 'first');
  });

  test('a clip sampled for an account that left is deleted, not sent', () async {
    const channel = MethodChannel('com.omi/chat_video');
    final sample = Directory.systemTemp.createTempSync('omi-sample');
    final frame = File('${sample.path}/0.jpg')..writeAsBytesSync([1]);
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, (_) async {
      SharedPreferencesUtil().uid = 'second';
      return {
        'frames': [frame.path],
        'times': [0.0],
        'duration': 1.0,
        'directory': sample.path
      };
    });
    ChatVideoSampler.debugSamplesOnHost = true;
    addTearDown(() {
      ChatVideoSampler.debugSamplesOnHost = false;
      messenger.setMockMethodCallHandler(channel, null);
      if (sample.existsSync()) sample.deleteSync(recursive: true);
    });
    SharedPreferencesUtil().uid = 'first';
    await expectLater(uploadFilesServer([File('clip.mp4')]), throwsException);
    expect(sample.existsSync(), isFalse);
  });

  test('files picked after the account changed are not attached', () async {
    final picker = _Picker();
    FilePicker.platform = picker;
    var uploads = 0;
    final provider = chat(upload: (files, {appId}) async {
      uploads++;
      return null;
    })
      ..selectFile();
    provider.clearUserData();
    picker.picked.complete(FilePickerResult([PlatformFile(name: 'first.pdf', size: 1, path: 'first.pdf')]));
    await pumpEventQueue();
    expect(provider.selectedFiles, isEmpty);
    expect(uploads, 0);
  });

  group('over a real request', () {
    late HttpServer server;
    late Completer<void> asked;
    late Completer<void> answer;
    late String reply;
    late int requests;

    setUp(() async {
      requests = 0;
      reply =
          '{"id":"first","created_at":"2026-01-01T00:00:00Z","sender":"ai","type":"text","text":"Hi","memories":[]}';
      HttpOverrides.global = null;
      AuthService.installLocalHarnessTokenGateway(_Account());
      AuthService.instance.markAuthenticatedUser('first');
      asked = Completer<void>();
      answer = Completer<void>();
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((request) async {
        await request.drain<void>();
        if (++requests == 1) asked.complete();
        await answer.future;
        request.response.write(reply);
        await request.response.close();
      });
      env.apiBaseUrl = 'http://${server.address.host}:${server.port}/';
    });

    tearDown(() => server.close(force: true));

    test('a cleared chat that answers late leaves the next chat alone', () async {
      final provider = chat()..addMessage(_row('first'));
      final clearing = provider.clearChat();
      await asked.future;
      provider.clearUserData();
      expect(provider.isClearingChat, isFalse);
      provider
        ..addMessage(_row('second'))
        ..setClearingChat(true);
      answer.complete();
      await clearing;

      expect(provider.messages.single.id, 'second');
      expect(provider.isClearingChat, isTrue);
    });

    for (final leaves in [false, true]) {
      testWidgets('a chat that could not be cleared is reported to ${leaves ? 'nobody else' : 'its account'}',
          (tester) async {
        await tester.pumpWidget(MaterialApp(
          navigatorKey: globalNavigatorKey,
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          home: const Scaffold(),
        ));
        await tester.runAsync(() async {
          final provider = chat()..addMessage(_row('first'));
          final clearing = provider.clearChat();
          await asked.future;
          if (leaves) provider.clearUserData();
          reply = 'not a chat';
          answer.complete();
          await clearing;
        });
        await tester.pump();
        expect(find.textContaining('Something went wrong'), leaves ? findsNothing : findsOneWidget);
        await tester.pumpWidget(const SizedBox());
      });
    }

    test('the rest of a voice note is not sent under the next account', () async {
      SharedPreferencesUtil().uid = 'first';
      final part = File('${Directory.systemTemp.path}/omi-voice-note-$pid.wav')..writeAsBytesSync([1, 2, 3]);
      addTearDown(part.deleteSync);
      final note = expectLater(transcribeVoiceMessage([part, part]), throwsA(isA<VoiceTranscriptionException>()));
      await asked.future;
      SharedPreferencesUtil().uid = 'second';
      reply = '{"transcript":"Hi"}';
      answer.complete();
      await note;

      expect(requests, 1);
    });

    test('the rest of the attachments is not sent under the next account', () async {
      SharedPreferencesUtil().uid = 'first';
      final note = File('${Directory.systemTemp.path}/omi-attachment-$pid.pdf')..writeAsBytesSync([1]);
      final clip = File('${Directory.systemTemp.path}/omi-attachment-$pid.mp4')..writeAsBytesSync([2]);
      addTearDown(note.deleteSync);
      addTearDown(clip.deleteSync);
      final sending = expectLater(uploadFilesServer([note, clip]), throwsException);
      await asked.future;
      SharedPreferencesUtil().uid = 'second';
      reply = '[{"id":"f","name":"a","mime_type":"application/pdf","openai_file_id":"x",'
          '"created_at":"2026-01-01T00:00:00Z","thumbnail":"","thumb_name":""}]';
      answer.complete();
      await sending;

      expect(requests, 1);
    });

    test('an app greeting that answers late is not added', () async {
      final provider = chat();
      final greeting = provider.sendInitialAppMessage(null);
      await asked.future;
      provider
        ..clearUserData()
        ..setSendingMessage(true);
      answer.complete();
      await greeting;

      expect(provider.messages, isEmpty);
      expect(provider.sendingMessage, isTrue);
    });
  });
}
