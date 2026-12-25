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
import 'package:omi/services/sockets/unsent_transcripts.dart';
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

  group("Omi's connection is lost while the provider still works", () {
    /// Drops the connection, says five seconds that the provider hears, then two more.
    _Session dropped(FakeAsync async) {
      final run = _Session(async);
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
        expect(run.unsent, isEmpty);
      });
    });

    test('with no way back, everything unsent is kept once Stop is done, and no audio is sent', () {
      fakeAsync((async) {
        final run = dropped(async);
        run.stop();
        run.provider.requests[1].answer('Omi was away');
        async.flushMicrotasks();
        async.elapse(const Duration(seconds: 10));
        expect(run.stopped, isTrue);
        expect(_words(run.unsent), ['said while', 'Omi was away']);
        expect(run.omi.audio, 0);
      });
    });

    test('a connection lost during the wait keeps the last answer', () {
      fakeAsync((async) {
        final run = _Session(async);
        run.speak(seconds: 2);
        run.stop();
        run.omi.drop();
        run.provider.requests.single.answer('last words');
        async.elapse(const Duration(seconds: 10));
        expect(run.stopped, isTrue);
        expect(_words(run.unsent), ['last words']);
      });
    });

    test('a connection that is made and lost again before Omi answers keeps the words', () {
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
        expect(_words(run.unsent), ['said while', 'Omi was away']);
      });
    });
  });

  group('kept words', () {
    const url = 'wss://api.omi.me/v4/listen?client_conversation_id=recording-1';
    late List<_OmiSocket> opened;
    late bool reachable, mayUpload, recording;
    late UnsentTranscripts kept;

    setUp(() {
      opened = [];
      reachable = mayUpload = true;
      recording = false;
      SharedPreferencesUtil().uid = 'a';
      kept = UnsentTranscripts(
        open: (asked, owner) {
          expect((asked, owner), (url, 'a'));
          opened.add(_OmiSocket()..reachable = reachable);
          return opened.last;
        },
        mayUpload: () => mayUpload,
      )..recording = () => recording;
    });

    String message(String text) => jsonEncode({
          'type': 'suggested_transcript',
          'segments': [
            {'text': text}
          ]
        });
    List<String> waiting() => SharedPreferencesUtil().unsentTranscripts('a');

    test('go back to their own recording when Omi is back, once', () {
      fakeAsync((async) {
        reachable = false;
        kept.keep('a', url, [message('one'), message('two')]);
        async.elapse(const Duration(seconds: 60));
        expect(opened, hasLength(1));
        expect(waiting(), hasLength(1));

        reachable = true;
        kept.send();
        async.elapse(const Duration(seconds: 10));
        expect(opened.last.words, ['one', 'two']);
        expect(opened.last.audio, 0);
        expect(waiting(), isEmpty);
        async.elapse(const Duration(minutes: 5));
        expect(opened, hasLength(2));
      });
    });

    test('stay when the connection drops before Omi can have taken them', () {
      fakeAsync((async) {
        kept.keep('a', url, [message('one')]);
        kept.send();
        async.elapse(const Duration(seconds: 3));
        opened.single.drop();
        async.elapse(const Duration(seconds: 7));
        expect(waiting(), hasLength(1));
      });
    });

    test('wait for the account check, a live recording and the choice to keep everything here', () {
      fakeAsync((async) {
        kept.keep('a', url, [message('one')]);
        mayUpload = false;
        kept.send();
        async.flushMicrotasks();
        mayUpload = true;
        recording = true;
        kept.send();
        async.flushMicrotasks();
        recording = false;
        SharedPreferencesUtil().saveBool('onDeviceTranscription.keepEverythingOnDevice', true);
        kept.send();
        async.flushMicrotasks();
        expect(opened, isEmpty);
        expect(waiting(), hasLength(1));
      });
    });

    test('of one account are not sent for the next one', () {
      fakeAsync((async) {
        kept.keep('a', url, [message('one')]);
        SharedPreferencesUtil().uid = 'b';
        kept.send();
        async.elapse(const Duration(minutes: 2));
        expect(opened, isEmpty);
        expect(waiting(), hasLength(1));
      });
    });
  });
}

List<String> _words(List<String> messages) => [
      for (final message in messages)
        for (final segment in jsonDecode(message)['segments'] as List) segment['text'] as String,
    ];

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
    keepPrimaryWhenSecondaryFails: true,
    onUnsentTranscripts: unsent.addAll,
  );
  final unsent = <String>[];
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
