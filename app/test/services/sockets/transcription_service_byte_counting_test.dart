import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import 'package:omi/services/capture/capture_controller.dart';
import 'package:omi/services/capture/end_checkpoint.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcription_service.dart';

class _ThrowingSink implements WebSocketSink {
  _ThrowingSink(this.failAt);
  final int failAt;
  int attempts = 0;
  bool closed = false;

  @override
  void add(dynamic data) {
    if (++attempts == failAt) throw StateError('closed');
  }

  @override
  Future<void> close([int? closeCode, String? closeReason]) async {
    closed = true;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Channel implements WebSocketChannel {
  _Channel(int failAt) : sink = _ThrowingSink(failAt);
  @override
  final _ThrowingSink sink;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeSocket implements IPureSocket {
  @override
  PureSocketStatus status = PureSocketStatus.connected;
  final List<dynamic> sent = [];
  IPureSocketListener? listener;
  bool dropOnSend = false;

  @override
  Future<bool> connect() async => true;

  @override
  Future<void> disconnect() async {}

  @override
  void onClosed() => listener?.onClosed();

  @override
  void onConnected() => listener?.onConnected();

  @override
  void onError(Object err, StackTrace trace) {}

  @override
  void onMessage(dynamic message) {}

  @override
  void send(dynamic message) {
    sent.add(message);
    if (dropOnSend) status = PureSocketStatus.notConnected;
  }

  @override
  void setListener(IPureSocketListener l) => listener = l;

  @override
  Future<void> stop() async {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  TranscriptSegmentSocketService serviceFor(IPureSocket socket) =>
      TranscriptSegmentSocketService.withSocket(16000, BleAudioCodec.opus, 'en', socket);

  group('TranscriptSegmentSocketService binary byte counting', () {
    for (final failAt in [1, 2]) {
      test('a closed sink on evidence write $failAt retires the socket without counting audio', () {
        final channel = _Channel(failAt);
        final service = serviceFor(PureSocket('ws://localhost')..attachChannelForTesting(channel));
        service.sendEvidenceFrame(WalFrame(
          payload: [1, 2, 3],
          syncKey: FrameSyncKey([1]),
          captureRoot: '12345678-1234-4234-8234-123456789abc',
          sourceFramePosition: 7,
          sourceClockEpoch: 2,
        ));
        expect(channel.sink.attempts, failAt);
        expect(channel.sink.closed, isTrue);
        expect(service.state, SocketServiceState.disconnected);
        expect(service.binaryAudioBytesSent, 0);
      });
    }

    test('ordinary audio, text and initial client state tolerate a closed sink', () async {
      TranscriptSegmentSocketService closedSink() =>
          serviceFor(PureSocket('ws://localhost')..attachChannelForTesting(_Channel(1)));
      final audio = closedSink();
      await audio.send(<int>[1, 2]);
      expect(audio.binaryAudioBytesSent, 0);
      expect(audio.state, SocketServiceState.disconnected);
      final text = closedSink();
      await text.sendText('control');
      expect(text.state, SocketServiceState.disconnected);
      final client = closedSink();
      client.onConnected();
      expect(client.state, SocketServiceState.disconnected);
    });

    test('End stays pending when the live write fails and confirms an accepted write', () {
      final service = serviceFor(PureSocket('ws://localhost')..attachChannelForTesting(_Channel(1)));
      final end = EndCheckpoint(endedAt: DateTime.utc(2027), targetPacket: 3);
      expect(CaptureController.sendEndCheckpoint(service, end, EndLane.pending), EndLane.pending);
      expect(service.state, SocketServiceState.disconnected);
      expect(CaptureController.sendEndCheckpoint(serviceFor(_FakeSocket()), end, EndLane.pending), EndLane.live);
    });

    test('counts List<int> frames sent while connected', () async {
      final socket = _FakeSocket();
      final service = serviceFor(socket);

      await service.send(List<int>.filled(320, 1));
      await service.send(List<int>.filled(80, 1));

      expect(service.binaryAudioBytesSent, 400);
    });

    test('versioned source control precedes its binary frame', () {
      final socket = _FakeSocket();
      final service = serviceFor(socket);
      service.sendEvidenceFrame(WalFrame(
        payload: [1, 2, 3],
        syncKey: FrameSyncKey([1]),
        captureRoot: '12345678-1234-4234-8234-123456789abc',
        sourceFramePosition: 7,
        sourceClockEpoch: 2,
      ));
      final control = jsonDecode(socket.sent.first as String) as Map<String, dynamic>;
      expect(control['type'], 'capture_evidence_frame');
      expect(control['version'], 1);
      expect(control['source_frame'], 7);
      expect(socket.sent.last, [1, 2, 3]);
      expect(service.binaryAudioBytesSent, 3);
    });

    test('does not count JSON control frames', () async {
      final socket = _FakeSocket();
      final service = serviceFor(socket);

      await service.send(jsonEncode({'type': 'start_onboarding'}));
      await service.sendText(jsonEncode({'type': 'ping'}));
      await service.send('plain string');

      expect(service.binaryAudioBytesSent, 0);
      expect(socket.sent, hasLength(3));
    });

    test('does not count frames enqueued while disconnected', () async {
      final socket = _FakeSocket()..status = PureSocketStatus.notConnected;
      final service = serviceFor(socket);

      await service.send(List<int>.filled(320, 1));

      expect(service.binaryAudioBytesSent, 0);
    });

    test('does not count a frame when the socket drops mid-send', () async {
      final socket = _FakeSocket()..dropOnSend = true;
      final service = serviceFor(socket);

      await service.send(List<int>.filled(320, 1));

      expect(service.binaryAudioBytesSent, 0);
    });

    test('resumes counting after the socket recovers', () async {
      final socket = _FakeSocket();
      final service = serviceFor(socket);

      socket.status = PureSocketStatus.notConnected;
      await service.send(List<int>.filled(100, 1));
      socket.status = PureSocketStatus.connected;
      await service.send(List<int>.filled(50, 1));

      expect(service.binaryAudioBytesSent, 50);
    });

    test('stop() marks the teardown as intentional', () async {
      final service = serviceFor(_FakeSocket());
      expect(service.stoppedIntentionally, isFalse);
      await service.stop();
      expect(service.stoppedIntentionally, isTrue);
    });

    test('a reconnect resets the counter and intent flag for the next session', () async {
      final socket = _FakeSocket();
      final service = serviceFor(socket);

      socket.onConnected();
      await service.send(List<int>.filled(320, 1));
      expect(service.binaryAudioBytesSent, 320);

      socket.status = PureSocketStatus.disconnected;
      socket.onClosed();
      socket.status = PureSocketStatus.connected;
      socket.onConnected();

      expect(service.binaryAudioBytesSent, 0);
      expect(service.stoppedIntentionally, isFalse);

      await service.send(List<int>.filled(100, 1));
      expect(service.binaryAudioBytesSent, 100);
    });

    test('a reconnect after a deliberate stop clears the intentional flag', () async {
      final socket = _FakeSocket();
      final service = serviceFor(socket);

      socket.onConnected();
      await service.stop();
      expect(service.stoppedIntentionally, isTrue);

      socket.status = PureSocketStatus.connected;
      socket.onConnected();
      expect(service.stoppedIntentionally, isFalse);
    });
  });
}
