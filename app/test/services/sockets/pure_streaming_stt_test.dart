import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/stt_response_schema.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/pure_streaming_stt.dart';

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

  @override
  Future<void> get ready => Future.value();

  @override
  int? get closeCode => null;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Listener implements IPureSocketListener {
  int connected = 0;
  int closed = 0;
  final List<Object> errors = [];
  final List<dynamic> messages = [];

  @override
  void onConnected() => connected++;

  @override
  void onClosed([int? closeCode]) => closed++;

  @override
  void onError(Object err, StackTrace trace) => errors.add(err);

  @override
  void onMessage(dynamic message) => messages.add(message);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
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

      healthy.controller.add('{"setupComplete": {}}');
      await Future<void>.delayed(Duration.zero);
      socket.send(Uint8List(16000));
      expect(healthy.sink.added, hasLength(2)); // setup + one audio chunk
    });

    test('speaks the gemini-live-1 protocol and holds audio until setup is confirmed', () async {
      final channel = _FakeChannel();
      late String url;
      final socket = GeminiStreamingSttSocket(
        apiKey: 'k',
        channelFactory: (u, __) {
          url = u;
          return channel;
        },
      );
      expect(await socket.connect(), isTrue);
      expect(url, contains('.v1beta.GenerativeService.BidiGenerateContent?key=k'));
      final setup = jsonDecode(channel.sink.added.single as String)['setup'];
      expect(setup['model'], 'models/gemini-live-1');
      expect(setup['inputAudioTranscription'], isEmpty);

      socket.send(Uint8List(16000));
      expect(channel.sink.added, hasLength(1));
      channel.controller.add('{"setupComplete": {}}');
      await Future<void>.delayed(Duration.zero);
      socket.send(Uint8List(320));

      final audio = jsonDecode(channel.sink.added.last as String)['realtimeInput']['audio'];
      expect(audio['mimeType'], 'audio/pcm;rate=16000');
      expect(base64Decode(audio['data'] as String), hasLength(16320)); // nothing said while waiting is lost
    });

    test('keeps words that arrive in the event that ends the turn', () async {
      final channel = _FakeChannel();
      final socket = GeminiStreamingSttSocket(apiKey: 'k', channelFactory: (_, __) => channel);
      final listener = _Listener();
      socket.setListener(listener);
      await socket.connect();

      channel.controller.add('{"serverContent": {"turnComplete": true, "inputTranscription": {"text": "last words"}}}');
      await Future<void>.delayed(Duration.zero);

      expect(jsonDecode(listener.messages.single as String)[0]['text'], 'last words');
    });
  });
}
