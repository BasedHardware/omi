import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:clock/clock.dart';
import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/stt_result.dart';
import 'package:omi/services/custom_stt_log_service.dart';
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
    CustomSttLogService.instance.clear();
  });

  test('120 replies reach the same conversation when the last one arrives after Stop', () {
    fakeAsync((async) {
      final run = _Session(async);
      for (var i = 1; i <= 120; i++) {
        run.speak(seconds: 5);
        async.elapse(const Duration(seconds: 5));
        if (i == 120) {
          run.socket.prepareForStop(clock.now(), () => true);
          run.stop();
          run.speak(seconds: 5); // never admit audio after Stop
          async.elapse(const Duration(milliseconds: 10080));
          expect(run.stopped, isFalse);
        }
        run.provider.requests.last.answer('part $i');
        async.flushMicrotasks();
      }
      expect(run.stopped, isFalse, reason: 'the last send is not a server echo');
      run.omi.echoWords('part 120');
      async.flushMicrotasks();
      expect(run.stopped, isTrue);
      expect(run.provider.requests, hasLength(120));
      expect(run.omi.words, [for (var i = 1; i <= 120; i++) 'part $i']);
      expect(run.socket.transcriptIncomplete, isFalse);
    });
  });

  test('an earlier transcript cannot acknowledge the final words, and a missing echo is bounded', () {
    fakeAsync((async) {
      final run = _Session(async);
      run.speak(seconds: 2);
      run.socket.prepareForStop(clock.now(), () => true);
      run.stop();
      run.provider.requests.single.answer('last');
      async.flushMicrotasks();
      run.omi.echoWords('earlier');
      async.elapse(const Duration(milliseconds: 14999));
      expect(run.stopped, isFalse);
      async.elapse(const Duration(milliseconds: 1));
      expect(run.stopped, isTrue);
      expect(run.socket.transcriptIncomplete, isTrue);
    });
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
      expect(run.socket.transcriptIncomplete, isFalse);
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

  test('Stop counts time spent saving the audio against the same deadline', () {
    fakeAsync((async) {
      final run = _Session(async);
      run.speak(seconds: 2);
      run.socket.prepareForStop(clock.now().subtract(const Duration(seconds: 4)), () => true);
      run.stop();
      async.elapse(const Duration(milliseconds: 10999));
      expect(run.stopped, isFalse);
      async.elapse(const Duration(milliseconds: 1));
      expect(run.stopped, isTrue);
      expect(run.socket.transcriptIncomplete, isTrue);
    });
  });

  test('a result arriving on resume after the deadline cannot race the suspended timer', () {
    fakeAsync((async) {
      final run = _Session(async);
      run.speak(seconds: 2);
      final tappedAt = clock.now();
      run.socket.prepareForStop(tappedAt, () => true);
      var now = tappedAt;
      withClock(Clock(() => now), () {
        run.stop();
        now = tappedAt.add(const Duration(seconds: 18));
        run.provider.requests.single.answer('late');
        async.flushMicrotasks();
      });
      expect(run.omi.words, isEmpty);
      expect(run.socket.transcriptIncomplete, isTrue);
      expect(run.stopped, isTrue);
    });
  });

  test('601 seconds of 16 kHz PCM stays partial even if every remaining request succeeds', () {
    fakeAsync((async) {
      final run = _Session(async);
      final primary = run.socket.primarySocket as PurePollingSocket;
      for (var second = 0; second < 601; second++) {
        run.speak(seconds: 1);
      }
      expect(primary.audioOffset, 1);
      expect(primary.bufferedBytes, 600 * _rate * 2);
      run.stop();
      for (var part = 0; part < 10; part++) {
        run.provider.requests[part].answer('minute $part');
        async.flushMicrotasks();
      }
      expect(run.stopped, isTrue);
      expect(run.omi.words, hasLength(10));
      expect(run.socket.transcriptIncomplete, isTrue);
    });
  });

  test('a provider that never answers holds Stop for fifteen seconds in all, and its late answer is dropped', () {
    fakeAsync((async) {
      final run = _Session(async);
      run.speak(seconds: 5);
      async.elapse(const Duration(seconds: 5));
      run.speak(seconds: 2);

      run.stop();
      async.elapse(const Duration(milliseconds: 14999));
      expect(run.stopped, isFalse);
      async.elapse(const Duration(milliseconds: 1));
      expect(run.stopped, isTrue);
      expect(run.socket.transcriptIncomplete, isTrue);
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
      async.elapse(const Duration(milliseconds: 7100));

      expect(run.provider.requests, hasLength(2));
      expect(run.stopped, isTrue);
      expect(run.omi.words, ['in time']);
      expect(run.socket.transcriptIncomplete, isTrue);
    });
  });

  group("Omi's connection is lost while the provider still works", () {
    /// Drops the connection, says five seconds that the provider hears, then two more.
    _Session dropped(FakeAsync async) {
      final run = _Session(async, connectionLimit: const Duration(seconds: 10));
      run.omi.drop();
      run.speak(seconds: 5);
      async.elapse(const Duration(seconds: 5));
      run.provider.requests[0].answer('said while');
      async.flushMicrotasks();
      run.speak(seconds: 2);
      return run;
    }

    test('Stop reconnects and sends what waited, then the last answer', () {
      fakeAsync((async) {
        final run = dropped(async);
        run.omi.reachable = true;
        run.stop();
        expect(run.stopped, isFalse);
        run.provider.requests[1].answer('Omi was away');
        async.flushMicrotasks();
        expect(run.omi.words, ['said while', 'Omi was away']);
        expect(run.stopped, isFalse, reason: 'Omi has not taken them yet');
        run.omi.echo();
        async.flushMicrotasks();
        expect(run.stopped, isTrue);
        expect(_lostCounts(), isEmpty);
      });
    });

    test('with no way back, the unsent words are lost and counted once, and no audio is sent', () {
      fakeAsync((async) {
        final run = dropped(async);
        run.stop();
        run.provider.requests[1].answer('Omi was away');
        async.flushMicrotasks();
        async.elapse(const Duration(seconds: 10));
        expect(run.stopped, isTrue);
        expect(_lostCounts(), [2]);
        expect(run.omi.audio, 0);
      });
    });

    test('a connection lost during the wait counts the last answer as lost', () {
      fakeAsync((async) {
        final run = _Session(async);
        run.speak(seconds: 2);
        run.stop();
        run.omi.drop();
        run.provider.requests.single.answer('last words');
        async.elapse(const Duration(seconds: 15));
        expect(run.stopped, isTrue);
        expect(run.socket.transcriptIncomplete, isTrue);
        expect(_lostCounts(), [1]);
      });
    });

    /// Stop reached Omi, the provider is done, and the connection breaks before Omi took the words.
    _Session brokenWhileStopWaits(FakeAsync async) {
      final run = dropped(async);
      run.omi.reachable = true;
      run.stop();
      run.provider.requests[1].answer('Omi was away');
      async.elapse(const Duration(seconds: 1));
      expect(run.stopped, isFalse);
      run.omi.drop();
      async.flushMicrotasks();
      expect(run.stopped, isFalse, reason: 'the words are waiting again, and there is time left');
      return run;
    }

    test('words put back by a second break are sent by the next try', () {
      fakeAsync((async) {
        final run = brokenWhileStopWaits(async);
        run.omi.words.clear();
        async.elapse(const Duration(seconds: 1));
        run.omi.reachable = true;
        async.elapse(const Duration(milliseconds: 3900));
        expect(run.omi.words, isEmpty, reason: 'the back-off is kept');
        async.elapse(const Duration(milliseconds: 200));
        expect(run.omi.words, ['said while', 'Omi was away']);
        expect(run.stopped, isFalse);
        run.omi.echo();
        async.flushMicrotasks();
        expect(run.stopped, isTrue);
        expect(_lostCounts(), isEmpty);
      });
    });

    test('a second break does not make Stop longer', () {
      fakeAsync((async) {
        final run = brokenWhileStopWaits(async);
        run.omi.reachable = true;
        async.elapse(const Duration(milliseconds: 8900));
        expect(run.stopped, isFalse, reason: 'sent again, not answered yet');
        async.elapse(const Duration(milliseconds: 200));
        expect(run.stopped, isTrue);
        expect(_lostCounts(), [2]);
      });
    });

    test('Stop ends early when no try can come within its limit', () {
      fakeAsync((async) {
        final run = dropped(async);
        run.stop();
        run.provider.requests[1].answer('Omi was away');
        async.elapse(const Duration(seconds: 1));
        expect(run.stopped, isTrue);
        expect(_lostCounts(), [2]);
      });
    });

    test('a connection that is made and lost again before Omi answers does not count as delivered', () {
      fakeAsync((async) {
        final run = dropped(async);
        run.omi.reachable = true;
        run.stop();
        async.flushMicrotasks();
        expect(run.omi.words, ['said while']);
        run.omi
          ..reachable = false
          ..drop();
        run.provider.requests[1].answer('Omi was away');
        async.elapse(const Duration(seconds: 10));
        expect(_lostCounts(), [2]);
      });
    });
  });
}

/// The number in each line that says how many messages were lost. The whole line is matched, so it
/// cannot carry any of the words.
List<int> _lostCounts() => [
      for (final entry in CustomSttLogService.instance.logs)
        if (RegExp(r'^Session ended with (\d+) transcript message\(s\) Omi did not take$').firstMatch(entry.message)
            case final match?)
          int.parse(match[1]!),
    ];

const _rate = 16000;

class _Session {
  _Session(this.async, {this.connectionLimit = AudioPollingConfig.defaultStopDrainLimit}) {
    socket.connect();
    async.flushMicrotasks();
    expect(socket.status, PureSocketStatus.connected);
  }

  final FakeAsync async;
  final Duration connectionLimit;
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
    stopDrainLimit: connectionLimit,
    forwardRawAudioToSecondary: false,
    keepPrimaryWhenSecondaryFails: true,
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
  int audio = 0;
  bool reachable = true;
  IPureSocketListener? _listener;
  @override
  PureSocketStatus status = PureSocketStatus.notConnected;

  /// The connection is lost and does not come back by itself.
  void drop() {
    reachable = false;
    status = PureSocketStatus.disconnected;
    _listener?.onClosed(1006);
  }

  void echo() => _listener?.onMessage('[]');
  void echoWords(String words) => _listener?.onMessage(jsonEncode([
        {'text': words}
      ]));

  @override
  Future<bool> connect() async {
    if (!reachable) return false;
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
    if (message is! String) {
      audio++;
      return;
    }
    for (final segment in jsonDecode(message)['segments'] as List) {
      words.add(segment['text'] as String);
    }
  }

  @override
  void setListener(IPureSocketListener listener) => _listener = listener;
  @override
  void onMessage(dynamic message) {}
  @override
  void onConnected() {}
  @override
  void onClosed([int? closeCode]) {}
  @override
  void onError(Object err, StackTrace trace) {}
}
