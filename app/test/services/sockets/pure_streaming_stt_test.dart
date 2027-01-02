import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/stt_response_schema.dart';
import 'package:omi/services/custom_stt_log_service.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/pure_streaming_stt.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

class _FakeSink implements WebSocketSink {
  final List<dynamic> added = [];
  int closeCalls = 0;
  bool throwOnAdd = false;

  @override
  void add(dynamic data) {
    if (throwOnAdd) throw StateError('sink closed');
    added.add(data);
  }

  @override
  Future close([int? closeCode, String? closeReason]) {
    closeCalls++;
    return Future.error(StateError('close failed'));
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeChannel implements WebSocketChannel {
  final StreamController<dynamic> controller = StreamController<dynamic>();
  @override
  final _FakeSink sink = _FakeSink();

  @override
  Stream get stream => controller.stream;

  Object? readyError;

  @override
  Future<void> get ready => readyError == null ? Future.value() : Future.error(readyError!);

  @override
  int? get closeCode => null;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Documents extends PathProviderPlatform {
  _Documents(this.path);

  final String path;

  @override
  Future<String> getApplicationDocumentsPath() async => path;
}

/// Every place a log line can end up: the custom STT screen, Talker and the debug log file.
Future<String> _allLogs() async {
  await DebugLogManager.logInfo('flush');
  final file = (await DebugLogManager.getLogFile())!;
  return [
    CustomSttLogService.instance.logsAsText,
    ...Logger.instance.talker.history.map((entry) => entry.generateTextMessage()),
    await file.readAsString(),
  ].join('\n');
}

class _Listener implements IPureSocketListener {
  int connected = 0;
  int closed = 0;
  final List<Object> errors = [];

  @override
  void onConnected() => connected++;

  @override
  void onClosed([int? closeCode]) => closed++;

  @override
  void onError(Object err, StackTrace trace) => errors.add(err);

  @override
  void onMessage(dynamic message) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory directory;
  late PathProviderPlatform previousProvider;

  setUpAll(() async {
    directory = await Directory.systemTemp.createTemp('stt-logs-');
    previousProvider = PathProviderPlatform.instance;
    PathProviderPlatform.instance = _Documents(directory.path);
  });

  tearDownAll(() async {
    PathProviderPlatform.instance = previousProvider;
    await directory.delete(recursive: true);
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'devLogsToFileEnabled': true});
    await SharedPreferencesUtil.init();
    CustomSttLogService.instance.clear();
    Logger.instance.talker.cleanHistory();
    await DebugLogManager.clear();
  });

  group('log redaction', () {
    const config = StreamingSttConfig(
      url: 'wss://stt.test/listen?key=synthetic-key',
      responseSchema: SttResponseSchema.deepgramLive,
    );

    test('Gemini connect failure does not log the API key', () async {
      final channel = _FakeChannel()
        ..readyError = WebSocketChannelException(
          "Connection to 'wss://generativelanguage.googleapis.com/ws/x?key=synthetic-key' was not upgraded to websocket",
        );
      final socket = GeminiStreamingSttSocket(apiKey: 'synthetic-key', channelFactory: (_, __) => channel);

      expect(await socket.connect(), isFalse);

      final logs = await _allLogs();
      expect(logs, contains('websocket'));
      expect(logs, isNot(contains('synthetic-key')));
    });

    test('Gemini parse failure does not log the transcript', () async {
      final channel = _FakeChannel();
      final socket = GeminiStreamingSttSocket(apiKey: 'k', channelFactory: (_, __) => channel);
      expect(await socket.connect(), isTrue);

      channel.controller.add('{"inputTranscription":{"text":"synthetic transcript leak"} BROKEN');
      await Future<void>.delayed(Duration.zero);

      final logs = await _allLogs();
      expect(logs, contains('parse_error (length='));
      expect(logs, isNot(contains('synthetic transcript leak')));
    });

    test('streaming parse failure does not log the transcript', () async {
      final channel = _FakeChannel();
      final socket = PureStreamingSttSocket(config: config, channelFactory: (_, __) => channel);
      expect(await socket.connect(), isTrue);

      channel.controller.add('{"text":"synthetic transcript leak" BROKEN');
      await Future<void>.delayed(Duration.zero);

      final logs = await _allLogs();
      expect(logs, contains('parse_error (length='));
      expect(logs, isNot(contains('synthetic transcript leak')));
    });

    test('streaming connect failure does not log the URL key', () async {
      final channel = _FakeChannel()
        ..readyError = WebSocketChannelException(
          "Connection to 'wss://stt.test/listen?key=synthetic-key' was not upgraded",
        );
      final socket = PureStreamingSttSocket(config: config, channelFactory: (_, __) => channel);

      expect(await socket.connect(), isFalse);

      final logs = await _allLogs();
      expect(logs, contains('websocket'));
      expect(logs, isNot(contains('synthetic-key')));
    });
  });

  group('PureStreamingSttSocket', () {
    test('stream error tears the socket down and stops keep-alive', () async {
      final channel = _FakeChannel();
      final socket = PureStreamingSttSocket(
        config: const StreamingSttConfig(
          url: 'wss://stt.test/listen',
          responseSchema: SttResponseSchema.deepgramLive,
          sendKeepAlive: true,
          keepAliveInterval: Duration(milliseconds: 20),
        ),
        channelFactory: (_, __) => channel,
      );
      final listener = _Listener();
      socket.setListener(listener);

      expect(await socket.connect(), isTrue);
      expect(socket.status, PureSocketStatus.connected);

      channel.controller.addError(StateError('connection reset'));
      await Future<void>.delayed(Duration.zero);

      expect(socket.status, PureSocketStatus.disconnected);
      expect(listener.errors, hasLength(1));
      expect(channel.sink.closeCalls, 1);

      final sentAfterError = channel.sink.added.length;
      await Future<void>.delayed(const Duration(milliseconds: 80));
      socket.send(Uint8List.fromList([1, 2, 3]));
      expect(channel.sink.added.length, sentAfterError);
    });
  });

  group('GeminiStreamingSttSocket', () {
    test('stream error tears the socket down and clears setup', () async {
      final channel = _FakeChannel();
      final socket = GeminiStreamingSttSocket(apiKey: 'k', channelFactory: (_, __) => channel);
      final listener = _Listener();
      socket.setListener(listener);

      expect(await socket.connect(), isTrue);
      expect(channel.sink.added, hasLength(1)); // setup message

      channel.controller.addError(StateError('connection reset'));
      await Future<void>.delayed(Duration.zero);

      expect(socket.status, PureSocketStatus.disconnected);
      expect(listener.errors, hasLength(1));
      expect(channel.sink.closeCalls, 1);

      socket.send(Uint8List(32000));
      expect(channel.sink.added, hasLength(1));
    });

    test('failed setup does not report connected, and a retry can connect', () async {
      final failing = _FakeChannel()..sink.throwOnAdd = true;
      final healthy = _FakeChannel();
      final queue = [failing, healthy];
      final socket = GeminiStreamingSttSocket(apiKey: 'k', channelFactory: (_, __) => queue.removeAt(0));
      final listener = _Listener();
      socket.setListener(listener);

      expect(await socket.connect(), isFalse);
      expect(socket.status, PureSocketStatus.notConnected);
      expect(listener.connected, 0);
      expect(listener.closed, 0);
      expect(failing.sink.closeCalls, 1);

      expect(await socket.connect(), isTrue);
      expect(socket.status, PureSocketStatus.connected);
      expect(listener.connected, 1);

      socket.send(Uint8List(16000));
      expect(healthy.sink.added, hasLength(2)); // setup + one audio chunk
    });
  });
}
