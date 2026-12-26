// Owns one rule: a typed chat turn belongs to the account that sends it. The real provider talks to a local
// server over the app's own transport, so both sides of the send are the real ones.

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/chat_session.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/backend/http/api/chat_sessions.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/voice_playback/omi_voice_playback_service.dart';
import 'package:omi/utils/analytics/registry/events.g.dart' show VoiceReplyPlaybackOutputRoute;
import 'package:omi/utils/platform/platform_manager.dart';

String _token(String account) {
  final exp = DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch ~/ 1000;
  return 'header.${base64Url.encode(utf8.encode(jsonEncode({'sub': account, 'exp': exp})))}.signature';
}

final class _Accounts implements AuthTokenGateway {
  String? uid;
  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async =>
      RefreshedAuthToken(token: _token(uid!), expirationTime: DateTime.now().add(const Duration(hours: 1)));
  @override
  Future<void> signOut() async => uid = null;
}

class _Server implements EnvFields {
  @override
  String apiBaseUrl = '';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Files extends FilePicker {
  _Files(this.picked);
  final Future<FilePickerResult?> picked;
  @override
  Future<FilePickerResult?> pickFiles({
    String? dialogTitle,
    String? initialDirectory,
    FileType type = FileType.any,
    List<String>? allowedExtensions,
    dynamic Function(FilePickerStatus)? onFileLoading,
    bool allowCompression = true,
    int compressionQuality = 30,
    bool allowMultiple = false,
    bool withData = false,
    bool withReadStream = false,
    bool lockParentWindow = false,
    bool readSequential = false,
  }) =>
      picked;
}

class _Sessions extends ChatSessionsApi {
  final created = Completer<void>();
  @override
  Future<ApiResult<ChatSessionSummary>> create() async {
    await created.future;
    return ApiSuccess(ChatSessionSummary(id: 'first-chat', title: '', updatedAt: DateTime.utc(2026)));
  }
}

ServerMessage _row(String id, String text, [MessageSender sender = MessageSender.ai]) =>
    ServerMessage(id, DateTime.utc(2026), text, sender, MessageType.text, null, false, [], [], []);

String _done(String text) => 'done: ${base64Encode(utf8.encode(jsonEncode({
          'id': 'answer',
          'created_at': '2026-01-01T00:00:00Z',
          'text': text,
          'sender': 'ai',
          'type': 'text',
        })))}\n\n';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const timeZone = MethodChannel('flutter_timezone');
  final local = _Server();
  late HttpServer server;
  late _Accounts accounts;

  /// What reached the server.
  final received = <String>[];

  /// Who uploaded which files, and what happens before the server answers.
  final uploads = <String>[];
  void Function()? onUpload;

  /// Holds the answer after its first words.
  late Completer<void> rest;

  setUpAll(() => Env.init(local));

  void signIn(String uid) {
    accounts.uid = uid;
    AuthService.instance.handleAuthUserChanged(uid);
    AuthService.instance.markAuthenticatedUser(uid);
    SharedPreferencesUtil()
      ..uid = uid
      ..authToken = _token(uid);
  }

  setUp(() async {
    HttpOverrides.global = null;
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    accounts = _Accounts();
    AuthService.installLocalHarnessTokenGateway(accounts);
    signIn('first');
    received.clear();
    uploads.clear();
    onUpload = null;
    rest = Completer<void>();
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      final body = await utf8.decodeStream(request);
      if (request.uri.path == '/v2/files') {
        final token = request.headers.value('authorization')!.split('.')[1];
        final names = [for (final name in RegExp('filename="([^"]+)"').allMatches(body)) name[1]!];
        final sender = (jsonDecode(utf8.decode(base64Url.decode(token))) as Map)['sub'];
        uploads.add('$sender: ${names.join(' ')}');
        onUpload?.call();
        request.response.write(jsonEncode([
          for (final name in names)
            {
              'id': 'id-$name',
              'name': name,
              'mime_type': 'image/png',
              'openai_file_id': 'x',
              'created_at': '2026-01-01T00:00:00Z'
            }
        ]));
        return request.response.close();
      }
      if (request.uri.path != '/v2/messages') return request.response.close();
      received.add((jsonDecode(body) as Map)['text'] as String);
      request.response
        ..bufferOutput = false
        ..write('data: Private words\n\n');
      await rest.future;
      request.response.write(_done('Private answer'));
      await request.response.close();
    });
    local.apiBaseUrl = 'http://${server.address.host}:${server.port}/';
  });

  tearDown(() async {
    messenger.setMockMethodCallHandler(timeZone, null);
    if (!rest.isCompleted) rest.complete();
    await server.close(force: true);
  });

  /// The next account has a chat of its own, long enough to have a row at every index of the last one.
  final theirs = [for (var i = 0; i < 6; i++) _row('b$i', 'Second $i')];

  final ways = <String, void Function(MessageProvider)>{
    'the account changes directly': (chat) {
      signIn('second');
      chat.clearUserData(ownerUid: 'first');
    },
    // Sign Out clears the chat first. Firebase signs out a moment later.
    'the account signs out': (chat) => chat.clearUserData(ownerUid: 'first'),
    'Firebase changes before the app hears of it': (_) => accounts.uid = 'second',
    'nothing clears the chat': (_) => signIn('second'),
  };

  Future<void> until(bool Function() done) async {
    for (var i = 0; i < 400 && !done(); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    expect(done(), isTrue);
  }

  /// The app's own speaker, with headphones on and speech that never ends by itself.
  OmiVoicePlaybackService speaker({Future<void> Function()? stop}) {
    final speech = OmiVoicePlaybackService.instance;
    speech.debugHooks = VoicePlaybackDebugHooks(
      initialize: () async {},
      configureSession: () async {},
      setSessionActive: (_) async {},
      probeOutput: () async => const VoicePlaybackOutputSnapshot(
          headphonesConnected: true, checkFailed: false, route: VoiceReplyPlaybackOutputRoute.bluetooth),
      synthesize: ({required text, voiceId}) => Completer<Uint8List?>().future,
      stopPlayback: stop ?? () async {},
      stopSpeak: () async {},
    );
    addTearDown(speech.debugReset);
    return speech;
  }

  for (final MapEntry(key: way, value: change) in ways.entries) {
    test('a message still being prepared is not sent when $way', () async {
      final zone = Completer<String>();
      messenger.setMockMethodCallHandler(timeZone, (_) => zone.future);
      final chat = MessageProvider();
      addTearDown(chat.dispose);
      chat
        ..setSendingMessage(true)
        ..addMessageLocally('My secret');
      final turn = chat.sendMessageStreamToServer('My secret');
      await pumpEventQueue();
      change(chat);
      chat.messages = List.of(theirs);
      zone.complete('UTC');
      await turn;
      await pumpEventQueue();

      expect(received, isEmpty);
      expect(chat.messages, theirs);
      expect(chat.chatMutationInProgress, isFalse);
    });

    test('a late word or answer does not reach the next list when $way', () async {
      final chat = MessageProvider();
      addTearDown(chat.dispose);
      chat.addMessageLocally('My secret');
      final turn = chat.sendMessageStreamToServer('My secret');
      await until(() => chat.messages.last.text.isNotEmpty);
      expect(received, ['My secret']);
      change(chat);
      chat.messages = List.of(theirs);
      rest.complete();
      await turn;
      await pumpEventQueue();

      expect(chat.messages, theirs);
      expect([for (final row in chat.messages) row.text], [for (var i = 0; i < 6; i++) 'Second $i']);
    });
  }

  test('a message waiting for its new chat is not sent, and that chat is not the next account\'s', () async {
    final sessions = _Sessions();
    final chat = MessageProvider(sessionsApi: sessions)..updateAppProvider(AppProvider());
    addTearDown(chat.dispose);
    expect(chat.startFreshChat(), isTrue);
    chat.addMessageLocally('My secret');
    final turn = chat.sendMessageStreamToServer('My secret');
    await pumpEventQueue();
    signIn('second');
    chat.clearUserData(ownerUid: 'first');
    expect(chat.canSwitchChat, isTrue, reason: 'the next account does not wait for it');
    chat.messages = List.of(theirs);
    sessions.created.complete();
    await turn;

    expect(received, isEmpty);
    expect(chat.chatSessionId, isNull);
    expect(chat.isFreshChat, isFalse);
    expect(chat.messages, theirs);
  });

  test('a message waiting for Omi to stop speaking is not sent', () async {
    final silent = Completer<void>();
    var speaking = false;
    final speech = speaker(stop: () async => speaking ? await silent.future : null);
    await speech.beginResponse(messageId: 'spoken');
    speech.updateStreamingResponse(messageId: 'spoken', fullText: 'A long answer.', isFinal: true);
    expect(speaking = speech.isSpeaking, isTrue);
    final chat = MessageProvider();
    addTearDown(chat.dispose);
    final turn = chat.sendMessageStreamToServer('My secret');
    signIn('second');
    chat.clearUserData(ownerUid: 'first');
    chat.messages = List.of(theirs);
    silent.complete();
    await turn;

    expect(received, isEmpty);
    expect(chat.messages, theirs);
    expect(chat.showTypingIndicator || chat.chatMutationInProgress, isFalse);
  });

  test('an answer to the pendant stops being spoken when its account leaves', () async {
    final speech = speaker();
    final chat = MessageProvider(
      voiceAudioFileSaver: (_, __, ___) async => File('/tmp/unused-voice-question.opus'),
      voiceReplyStreamer: (_, {language, source, abort, session, onDispatch}) => Stream.value(ServerMessageChunk(
          'answer', '', MessageChunkType.done,
          message: _row('answer', 'Your appointment with the doctor is on Friday.'))),
    );
    addTearDown(chat.dispose);
    final result = await chat.sendVoiceMessageStreamToServer([
      [1]
    ], codec: BleAudioCodec.opus, playResponseAudio: true, session: AuthService.instance.cachedAccountSession);
    expect(result.answer, isNotNull);
    expect(speech.isSpeaking, isTrue);
    chat.clearUserData(ownerUid: 'first');
    await pumpEventQueue();
    expect(speech.isSpeaking, isFalse);
  });

  group('attachments', () {
    late Directory folder;
    late String photo, clip;
    late MessageProvider chat;
    late Completer<List<String>> picked;
    setUp(() {
      folder = Directory.systemTemp.createTempSync('attachments_');
      photo = (File('${folder.path}/photo.png')..writeAsStringSync('photo')).path;
      clip = (File('${folder.path}/clip.mp4')..writeAsStringSync('clip')).path;
      chat = MessageProvider();
      picked = Completer();
      const images = MethodChannel('plugins.flutter.io/image_picker');
      messenger.setMockMethodCallHandler(images, (call) async {
        final paths = await picked.future;
        return call.method == 'pickMedia' ? paths : paths.first;
      });
      FilePicker.platform = _Files(picked.future
          .then((paths) => FilePickerResult([for (final path in paths) PlatformFile(name: 'x', size: 1, path: path)])));
      addTearDown(() {
        messenger.setMockMethodCallHandler(images, null);
        chat.dispose();
        folder.deleteSync(recursive: true);
      });
    });

    final pickers = <String, void Function()>{
      'camera': () => chat.captureImage(),
      'photo library': () => chat.selectImage(),
      'file picker': () => chat.selectFile(),
    };
    for (final MapEntry(key: name, value: pick) in pickers.entries) {
      test('one from the $name is uploaded and ready to send', () async {
        pick();
        picked.complete([photo]);
        await until(() => chat.uploadedFiles.isNotEmpty);
        expect(uploads, ['first: photo.png']);
        expect(chat.uploadedFiles.single.id, 'id-photo.png');
      });

      test('one from the $name is dropped when its account left while it was picked', () async {
        pick();
        await pumpEventQueue();
        signIn('second');
        chat.clearUserData(ownerUid: 'first');
        picked.complete([photo]);
        await pumpEventQueue(times: 200);
        expect(chat.selectedFiles, isEmpty);
        expect(uploads, isEmpty);
      });
    }

    test('the rest are not uploaded once their account has left', () async {
      onUpload = () {
        signIn('second');
        chat.clearUserData(ownerUid: 'first');
      };
      chat.selectedFiles = [File(photo), File(clip)];
      chat.selectedFileTypes = ['image', 'video'];
      expect(await chat.uploadFiles(chat.selectedFiles, null), isNull);
      expect(uploads, ['first: photo.png']);
      expect(chat.uploadedFiles, isEmpty);
    });
  });

  test('the turn of the next account is not ended by the last one', () async {
    final zone = Completer<String>();
    messenger.setMockMethodCallHandler(timeZone, (_) => zone.future);
    final chat = MessageProvider();
    addTearDown(chat.dispose);
    final first = chat.sendMessageStreamToServer('My secret');
    await pumpEventQueue();
    signIn('second');
    chat.clearUserData(ownerUid: 'first');
    chat
      ..setSendingMessage(true)
      ..addMessageLocally('Hello');
    final second = chat.sendMessageStreamToServer('Hello');
    await first;
    expect(chat.sendingMessage && chat.showTypingIndicator && chat.canStopReply, isTrue);
    zone.complete('UTC');
    rest.complete();
    await second;
    expect(received, ['Hello']);
    expect(chat.messages.last.text, 'Private answer');
    expect(chat.chatMutationInProgress, isFalse);
  });

  test('history the last account asked for does not reach the next list, nor does its app', () async {
    final history = Completer<List<ServerMessage>>();
    final apps = AppProvider()..setSelectedChatAppId('my-private-app');
    addTearDown(apps.dispose);
    final chat = MessageProvider()
      ..updateAppProvider(apps)
      ..legacyMessagesLoader = ({appId, dropdownSelected = false}) => history.future;
    addTearDown(chat.dispose);
    final read = chat.refreshMessages();
    signIn('second');
    chat.clearUserData(ownerUid: 'first');
    apps.clearUserData();
    chat.messages = List.of(theirs);
    history.complete([_row('a', 'Private history')]);
    await read;
    expect(chat.messages, theirs);
    expect(apps.selectedChatAppId, isEmpty);
  });
}
