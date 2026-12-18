import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/stt_response_schema.dart';
import 'package:omi/services/custom_stt_log_service.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/pure_streaming_stt.dart';

class _FakeSink implements WebSocketSink {
  final List<dynamic> added = [];

  @override
  void add(dynamic data) => added.add(data);

  @override
  Future close([int? closeCode, String? closeReason]) => Future.value();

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
  Future<void> get ready => Future.value();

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

  @override
  void onConnected() {}

  @override
  void onClosed([int? closeCode]) => closeCodes.add(closeCode);

  @override
  void onError(Object err, StackTrace trace) => errors.add(err);

  @override
  void onMessage(dynamic message) {}
}

const _serviceId = 'close-test';

List<CustomSttLogEntry> _closeLogs() =>
    CustomSttLogService.instance.logs.where((l) => l.source == _serviceId && l.message.startsWith('Closed')).toList();

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late List<_FakeChannel> channels;
  late PureStreamingSttSocket socket;
  late _Listener listener;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    CustomSttLogService.instance.clear();
    channels = [];
    socket = PureStreamingSttSocket(
      config: const StreamingSttConfig(
        url: 'wss://stt.test/listen',
        responseSchema: SttResponseSchema.deepgramLive,
        serviceId: _serviceId,
      ),
      channelFactory: (_, __) {
        final channel = _FakeChannel();
        channels.add(channel);
        return channel;
      },
    );
    listener = _Listener();
    socket.setListener(listener);
  });

  test('a stale connection closing after a reconnect does not close the new one', () async {
    expect(await socket.connect(), isTrue);
    await socket.disconnect();
    expect(listener.closeCodes, hasLength(1));

    expect(await socket.connect(), isTrue);
    await channels.first.serverClose(1000);
    await pumpEventQueue();

    expect(listener.closeCodes, hasLength(1));
    expect(socket.status, PureSocketStatus.connected);

    // The new connection still reports its own server close.
    await channels.last.serverClose(1011);
    await pumpEventQueue();

    expect(listener.closeCodes, [null, 1011]);
    expect(socket.status, PureSocketStatus.disconnected);
    expect(_closeLogs().first.level, CustomSttLogLevel.warning);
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

    expect(listener.closeCodes, [1000]);
    expect(socket.status, PureSocketStatus.connected);
  });

  test('a client disconnect reports one normal close, logged as info', () async {
    expect(await socket.connect(), isTrue);
    await socket.disconnect();
    // The provider answers CloseStream by closing the socket.
    await channels.single.serverClose(1000);
    await pumpEventQueue();

    expect(listener.closeCodes, hasLength(1));
    expect(_closeLogs().map((l) => l.level), [CustomSttLogLevel.info]);
  });

  test('a server close on the current connection reports once, logged as warning', () async {
    expect(await socket.connect(), isTrue);
    await channels.single.serverClose(1011);
    await pumpEventQueue();

    expect(listener.closeCodes, [1011]);
    expect(socket.status, PureSocketStatus.disconnected);

    await socket.stop();

    expect(listener.closeCodes, [1011]);
    expect(_closeLogs().map((l) => l.level), [CustomSttLogLevel.warning]);
  });
}
