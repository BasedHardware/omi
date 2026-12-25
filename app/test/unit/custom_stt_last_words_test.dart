import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/stt_result.dart';
import 'package:omi/services/sockets/composite_transcription_socket.dart';
import 'package:omi/services/sockets/pure_polling.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/utils/audio/audio_transcoder.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Stop with your own transcription provider: the real polling socket under the real composite, as
/// TranscriptSocketServiceFactory builds them, with only the provider and Omi's socket faked.
void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('a request already out when Stop is tapped still delivers its words, then the rest', () {
    fakeAsync((async) {
      final run = _Session(async);
      run.speak(seconds: 5);
      async.elapse(const Duration(seconds: 5)); // the timer sends the first five seconds
      expect(run.provider.requests, hasLength(1));
      run.speak(seconds: 2);

      run.stop();
      async.elapse(const Duration(seconds: 3));
      expect(run.stopped, isFalse);
      run.provider.requests[0].answer('almost the');
      async.flushMicrotasks();
      run.provider.requests[1].answer('last words');
      async.flushMicrotasks();

      expect(run.omi.words, ['almost the', 'last words']);
      expect(run.stopped, isTrue);
      expect(run.omi.status, PureSocketStatus.disconnected);
    });
  });

  test('a tail shorter than one ordinary request is sent when Stop is tapped', () {
    fakeAsync((async) {
      final run = _Session(async);
      run.speak(seconds: 0.5);

      run.stop();
      expect(run.provider.requests, hasLength(1));
      run.provider.requests.single.answer('bye');
      async.flushMicrotasks();

      expect(run.omi.words, ['bye']);
      expect(run.stopped, isTrue);
    });
  });

  test('a scrap too short for any provider is not sent', () {
    fakeAsync((async) {
      final run = _Session(async);
      run.speak(seconds: 0.05);

      run.stop();

      expect(run.provider.requests, isEmpty);
      expect(run.stopped, isTrue);
    });
  });

  test('a provider that never answers holds Stop for ten seconds in all, and its late answer is dropped', () {
    fakeAsync((async) {
      final run = _Session(async);
      run.speak(seconds: 5);
      async.elapse(const Duration(seconds: 5));
      run.speak(seconds: 2);

      run.stop();
      async.elapse(const Duration(milliseconds: 9900));
      expect(run.stopped, isFalse);
      async.elapse(const Duration(milliseconds: 200));
      expect(run.stopped, isTrue);
      expect(run.omi.status, PureSocketStatus.disconnected);

      run.provider.requests.single.answer('too late');
      async.elapse(const Duration(minutes: 1));
      expect(run.provider.requests, hasLength(1), reason: 'nothing is sent after the session ended');
      expect(run.omi.words, isEmpty);
    });
  });

  test('the deadline covers a request that is out and the ones after it together', () {
    fakeAsync((async) {
      final run = _Session(async);
      run.speak(seconds: 5);
      async.elapse(const Duration(seconds: 5));
      run.speak(seconds: 2);

      run.stop();
      async.elapse(const Duration(seconds: 8));
      run.provider.requests[0].answer('in time');
      async.elapse(const Duration(milliseconds: 2100));

      expect(run.provider.requests, hasLength(2));
      expect(run.stopped, isTrue);
      expect(run.omi.words, ['in time']);
    });
  });
}

const _rate = 16000;

class _Session {
  _Session(this.async) {
    socket.connect();
    async.flushMicrotasks();
    expect(socket.status, PureSocketStatus.connected);
  }

  final FakeAsync async;
  final provider = _ManualProvider();
  final omi = _OmiSocket();
  late final socket = CompositeTranscriptionSocket(
    primarySocket: PurePollingSocket(
      config: AudioPollingConfig(
        bufferDuration: const Duration(seconds: 5),
        minBufferSizeBytes: _rate * 2,
        transcoder: PcmToWavTranscoder(sampleRate: _rate),
      ),
      sttProvider: provider,
    ),
    secondarySocket: omi,
    forwardRawAudioToSecondary: false,
  );
  bool stopped = false;

  void speak({required double seconds}) => socket.send(Uint8List((_rate * 2 * seconds).round()));

  void stop() {
    socket.stop().then((_) => stopped = true);
    async.flushMicrotasks();
  }
}

class _Request {
  final _result = Completer<SttTranscriptionResult?>();
  void answer(String text) =>
      _result.complete(SttTranscriptionResult(segments: [SttSegment(text: text, start: 0, end: 1)]));
}

class _ManualProvider implements ISttProvider {
  final requests = <_Request>[];

  @override
  Future<SttTranscriptionResult?> transcribe(Uint8List audioData, {double audioOffsetSeconds = 0}) {
    requests.add(_Request());
    return requests.last._result.future;
  }

  @override
  void dispose() {}
}

class _OmiSocket implements IPureSocket {
  final words = <String>[];
  @override
  PureSocketStatus status = PureSocketStatus.notConnected;

  @override
  Future<bool> connect() async {
    status = PureSocketStatus.connected;
    return true;
  }

  @override
  Future<void> disconnect() async => status = PureSocketStatus.disconnected;

  @override
  Future<void> stop() => disconnect();

  @override
  void send(dynamic message) {
    expect(status, PureSocketStatus.connected);
    if (message is! String) return;
    for (final segment in jsonDecode(message)['segments'] as List) {
      words.add(segment['text'] as String);
    }
  }

  @override
  void setListener(IPureSocketListener listener) {}
  @override
  void onMessage(dynamic message) {}
  @override
  void onConnected() {}
  @override
  void onClosed([int? closeCode]) {}
  @override
  void onError(Object err, StackTrace trace) {}
}
