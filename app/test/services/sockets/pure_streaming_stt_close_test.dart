import 'dart:async';
import 'dart:io';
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
  int closes = 0;

  @override
  void add(dynamic data) => added.add(data);

  @override
  Future close([int? closeCode, String? closeReason]) async {
    closes++;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A channel whose server side the test drives: [serverClose] ends the stream
/// the way a real close frame does, so the socket's onDone runs.
class _FakeChannel implements WebSocketChannel {
  final StreamController<dynamic> _controller = StreamController<dynamic>();
  int? _closeCode;

  @override
  final _FakeSink sink = _FakeSink();

  @override
  Stream get stream => _controller.stream;

  @override
  final Future<void> ready;

  _FakeChannel([Future<void>? handshake]) : ready = handshake ?? Future.value();

  @override
  int? get closeCode => _closeCode;

  Future<void> serverClose(int code) async {
    _closeCode = code;
    await _controller.close();
  }

  void serverError(Object error) => _controller.addError(error);

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Listener implements IPureSocketListener {
  final List<int?> closeCodes = [];
  final List<Object> errors = [];
  final List<dynamic> messages = [];

  @override
  void onConnected() {}

  @override
  void onClosed([int? closeCode]) => closeCodes.add(closeCode);

  @override
  void onError(Object err, StackTrace trace) => errors.add(err);

  @override
  void onMessage(dynamic message) => messages.add(message);
}

const _serviceId = 'close-test';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late List<_FakeChannel> channels;
  late PureStreamingSttSocket socket;
  late _Listener listener;
  Completer<void>? handshake;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    channels = [];
    handshake = null;
    socket = PureStreamingSttSocket(
      config: const StreamingSttConfig(
        url: 'wss://stt.test/listen',
        responseSchema: SttResponseSchema.deepgramLive,
        serviceId: _serviceId,
      ),
      channelFactory: (_, __) {
        final channel = _FakeChannel(handshake?.future);
        channels.add(channel);
        return channel;
      },
    );
    listener = _Listener();
    socket.setListener(listener);
  });

  GeminiStreamingSttSocket gemini() => GeminiStreamingSttSocket(
        apiKey: 'test',
        channelFactory: (_, __) {
          final channel = _FakeChannel(handshake?.future);
          channels.add(channel);
          return channel;
        },
      )..setListener(listener);

  for (final useGemini in [false, true]) {
    group(useGemini ? 'Gemini handshake' : 'Streaming STT handshake', () {
      late IPureSocket live;

      setUp(() {
        handshake = Completer<void>();
        live = useGemini ? gemini() : socket;
      });

      for (final error in [
        TimeoutException('timeout'),
        const SocketException('offline'),
        WebSocketChannelException('rejected'),
        StateError('unexpected'),
      ]) {
        test('${error.runtimeType} closes the failed channel without reporting a disconnect', () async {
          final pending = live.connect();
          handshake!.completeError(error);
          expect(await pending, isFalse);
          expect(channels.single.sink.closes, 1);
          expect(live.status, PureSocketStatus.notConnected);
          await live.disconnect();
          expect(listener.closeCodes, isEmpty);
          expect(channels.single.sink.closes, 1);
        });
      }

      test('ready after disconnect cannot revive the socket', () async {
        final pending = live.connect();
        await live.disconnect();
        handshake!.complete();
        expect(await pending, isFalse);
        expect(live.status, PureSocketStatus.disconnected);
        expect(channels.single.sink.closes, 1);
        expect(listener.closeCodes, [null]);
      });

      for (final fails in [false, true]) {
        test('late ${fails ? 'failure' : 'success'} retires only the superseded channel', () async {
          final pending = live.connect();
          final first = handshake!;
          live.onClosed();
          handshake = null;
          expect(await live.connect(), isTrue);

          if (fails) {
            first.completeError(StateError('late failure'));
          } else {
            first.complete();
          }
          expect(await pending, isFalse);
          expect(channels.first.sink.closes, 1);
          expect(channels.last.sink.closes, 0);
          expect(live.status, PureSocketStatus.connected);
          await channels.last.serverClose(1000);
          expect(listener.closeCodes, [null, 1000]);
        });
      }
    });
  }

  test('Gemini ignores late words, errors and close from retired connections', () async {
    final live = gemini();
    expect(await live.connect(), isTrue);
    await live.disconnect();
    expect(await live.connect(), isTrue);
    const words = '{"serverContent":{"inputTranscription":{"text":"hello"}}}';
    channels.first._controller.add(words);
    await channels.first.serverClose(1000);
    expect(listener.messages, isEmpty);
    expect(listener.closeCodes, [null]);
    await live.disconnect();
    expect(await live.connect(), isTrue);
    channels[1].serverError(StateError('late error'));
    channels.last._controller.add(words);
    await pumpEventQueue();
    expect(listener.errors, isEmpty);
    expect(listener.messages, hasLength(1));
    expect(live.status, PureSocketStatus.connected);
    await channels.last.serverClose(1011);
    expect(listener.closeCodes, [null, null, 1011]);
  });

  test('Gemini stop drains final words without clearing the replacement setup or audio', () async {
    final live = gemini();
    expect(await live.connect(), isTrue);
    final stopping = live.stop();
    channels.first._controller.add('{"serverContent":{"inputTranscription":{"text":"final"}}}');
    await channels.first.serverClose(1000);
    expect(listener.messages, hasLength(1));
    expect(await live.connect(), isTrue);
    live.send(Uint8List(8000));
    await stopping;
    live.send(Uint8List(8000));
    expect(channels.last.sink.closes, 0);
    expect(channels.last.sink.added, hasLength(2)); // Setup and both halves of the audio.
    expect(listener.closeCodes, [1000]);
    expect(live.status, PureSocketStatus.connected);
    await channels.last.serverClose(1000);
  });

  test('a stale connection closing after a reconnect does not close the new one', () async {
    expect(await socket.connect(), isTrue);
    await socket.disconnect();
    expect(listener.closeCodes, hasLength(1));

    expect(await socket.connect(), isTrue);
    channels.first._controller.add('{"type":"Results","channel":{"alternatives":[{"transcript":"old words"}]}}');
    await channels.first.serverClose(1000);
    expect(listener.messages, isEmpty);
    await pumpEventQueue();

    expect(listener.closeCodes, hasLength(1));
    expect(socket.status, PureSocketStatus.connected);

    // The new connection still reports its own server close.
    await channels.last.serverClose(1011);
    await pumpEventQueue();

    expect(listener.closeCodes, [null, 1011]);
    expect(socket.status, PureSocketStatus.disconnected);
  });

  test('a stale connection erroring after a reconnect does not reach the listener', () async {
    expect(await socket.connect(), isTrue);
    await socket.disconnect();

    expect(await socket.connect(), isTrue);
    channels.first.serverError(StateError('connection reset'));
    await pumpEventQueue();

    expect(listener.errors, isEmpty);
    expect(socket.status, PureSocketStatus.connected);
  });

  test('a disconnect that overlaps a reconnect leaves the new connection open', () async {
    expect(await socket.connect(), isTrue);
    final disconnecting = socket.disconnect();
    // The provider hangs up during the final-results wait and the app reconnects.
    await channels.first.serverClose(1000);
    await pumpEventQueue();
    expect(await socket.connect(), isTrue);

    await disconnecting;
    expect(channels.last.sink.closes, 0);

    expect(listener.closeCodes, [1000]);
    expect(socket.status, PureSocketStatus.connected);
  });

  test('a client disconnect followed by server close reports once', () async {
    expect(await socket.connect(), isTrue);
    await socket.disconnect();
    await channels.single.serverClose(1000);
    await pumpEventQueue();
    expect(listener.closeCodes, hasLength(1));
  });
}
