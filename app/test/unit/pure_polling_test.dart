import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:fake_async/fake_async.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/stt_result.dart';
import 'package:omi/services/on_device/on_device_usage.dart';
import 'package:omi/services/sockets/pure_polling.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/utils/audio/audio_transcoder.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('a failed transcribe keeps the audio buffered and does not tear the socket down', () async {
    final provider = _FakeSttProvider();
    provider.enqueueError(Exception('connection refused'));
    provider.enqueueSuccess(SttTranscriptionResult(segments: [SttSegment(text: 'hi', start: 0, end: 1)]));

    final socket = PurePollingSocket(config: const AudioPollingConfig(minBufferSizeBytes: 1), sttProvider: provider);
    final listener = _FakeListener();
    socket.setListener(listener);

    expect(await socket.connect(), isTrue);

    socket.send(Uint8List.fromList([1, 2, 3]));
    await socket.flushNow();

    // The failed attempt must not be reported as a fatal socket error/close —
    // that used to tear down the whole composite (including the healthy
    // secondary/raw-audio socket) on every transient STT hiccup.
    expect(listener.errors, isEmpty);
    expect(listener.closes, isEmpty);
    expect(socket.status, PureSocketStatus.connected);
    expect(socket.isBuffering, isTrue);
    expect(socket.bufferingSince, isNotNull);

    // More audio arrives while still "offline".
    socket.send(Uint8List.fromList([4, 5, 6]));
    await socket.flushNow();

    // The retry sends the failed request again exactly as it was; the audio
    // captured since follows in the next request. Nothing was dropped while offline.
    expect(provider.receivedCalls.last, [1, 2, 3]);
    expect(listener.messages, hasLength(1));
    expect(socket.isBuffering, isFalse);
    expect(socket.bufferingSince, isNull);
    expect(socket.bufferedBytes, 3);
    await socket.flushNow();
    expect(provider.receivedCalls.last, [4, 5, 6]);
    expect(socket.bufferedBytes, 0);
  });

  test('the buffering reason names why the last attempt failed and clears on success', () async {
    final provider = _FakeSttProvider()
      ..enqueueError(const SttProviderFailure(SttFailureKind.needsAttention, 'http_401', statusCode: 401))
      ..enqueueError(const SttProviderFailure(SttFailureKind.retryable, SttProviderFailure.phoneHotReason))
      ..enqueueError(const SttProviderFailure(SttFailureKind.rejected, 'http_400', statusCode: 400))
      ..enqueueError(Exception('connection refused'))
      ..enqueueSuccess(SttTranscriptionResult(segments: [SttSegment(text: 'hi', start: 0, end: 1)]));
    final socket = PurePollingSocket(config: const AudioPollingConfig(minBufferSizeBytes: 1), sttProvider: provider);
    socket.setListener(_FakeListener());
    await socket.connect();
    expect(socket.bufferingReason, isNull);

    socket.send(Uint8List.fromList([1, 2, 3]));
    await socket.flushNow();
    expect(socket.bufferingReason, SttBufferingReason.checkKey);
    await socket.flushNow();
    expect(socket.bufferingReason, SttBufferingReason.phoneWarm);
    await socket.flushNow();
    expect(socket.bufferingReason, SttBufferingReason.refused);
    socket.send(Uint8List.fromList([4, 5, 6]));
    await socket.flushNow();
    expect(socket.bufferingReason, SttBufferingReason.unreachable);
    await socket.flushNow();
    expect(socket.isBuffering, isFalse);
    expect(socket.bufferingReason, isNull);
  });

  test('a slow provider stays single-flight beyond the former polling timeout', () {
    fakeAsync((async) {
      final provider = _HangingSttProvider();
      final socket = PurePollingSocket(
        config: const AudioPollingConfig(minBufferSizeBytes: 1),
        sttProvider: provider,
      );
      final listener = _FakeListener();
      socket.setListener(listener);
      socket.connect();
      async.flushMicrotasks();
      socket.send(Uint8List.fromList([1, 2, 3]));
      socket.flushNow();
      async.elapse(const Duration(seconds: 65));
      expect(provider.calls, 1, reason: 'timer ticks cannot overlap an active provider operation');
      socket.send(Uint8List.fromList([4]));
      // A provider deadline reports failure only after it has stopped its work.
      provider.pending.completeError(TimeoutException('native work cancelled'));
      async.flushMicrotasks();
      expect(socket.isBuffering, isTrue);
      expect(socket.bufferedBytes, 4);
      provider.hang = false;
      socket.flushNow();
      async.flushMicrotasks();
      expect(provider.calls, 2);
      expect(provider.lastAudio, [1, 2, 3], reason: 'the failed request goes again as it was');
      expect(listener.messages, hasLength(1));
      expect(socket.isBuffering, isFalse);
      expect(socket.bufferedBytes, 1);
      socket.stop();
      async.flushMicrotasks();
    });
  });

  test('a late provider result cannot publish into a stopped socket', () {
    fakeAsync((async) {
      final provider = _HangingSttProvider();
      final socket = PurePollingSocket(config: const AudioPollingConfig(minBufferSizeBytes: 1), sttProvider: provider);
      final listener = _FakeListener();
      socket.setListener(listener);
      socket.connect();
      async.flushMicrotasks();
      socket.send(Uint8List.fromList([1]));
      socket.flushNow();
      socket.stop();
      async.elapse(AudioPollingConfig.defaultStopDrainLimit);
      expect(socket.transcriptIncomplete, isTrue);
      provider.pending.complete(SttTranscriptionResult(segments: [SttSegment(text: 'late', start: 0, end: 1)]));
      async.flushMicrotasks();
      expect(listener.messages, isEmpty);
      expect(socket.bufferedBytes, 0);
      expect(socket.audioOffset, 0);
    });
  });

  test('keeps retrying on every subsequent flush while the endpoint stays down', () async {
    final provider = _FakeSttProvider()..alwaysThrow(Exception('still down'));

    final socket = PurePollingSocket(config: const AudioPollingConfig(minBufferSizeBytes: 1), sttProvider: provider);
    socket.setListener(_FakeListener());
    await socket.connect();

    socket.send(Uint8List.fromList([1]));
    await socket.flushNow();
    socket.send(Uint8List.fromList([2]));
    await socket.flushNow();
    socket.send(Uint8List.fromList([3]));
    await socket.flushNow();

    // Each attempt is the same failed request; the audio captured meanwhile waits behind it.
    expect(provider.receivedCalls, [
      [1],
      [1],
      [1],
    ]);
    expect(socket.bufferedBytes, 3);
  });

  // 200 bytes of 100 Hz mono 16-bit PCM is one second of source audio.
  Uint8List second(int fill) => Uint8List(200)..fillRange(0, 200, fill);
  AudioPollingConfig clocked({Duration maxRequestAudio = const Duration(seconds: 60)}) => AudioPollingConfig(
        bufferDuration: const Duration(seconds: 5),
        minBufferSizeBytes: 1,
        transcoder: RawPcmTranscoder(sampleRate: 100),
        maxRequestAudio: maxRequestAudio,
      );
  final hi = SttTranscriptionResult(segments: [SttSegment(text: 'hi', start: 0, end: 1)]);

  test('refused audio is dropped once, never sent again, and the timeline moves past it', () async {
    final provider = _FakeSttProvider()
      ..enqueueError(const SttProviderFailure(SttFailureKind.rejected, 'http_400', statusCode: 400))
      ..enqueueSuccess(hi);
    final socket = PurePollingSocket(config: clocked(), sttProvider: provider);
    final listener = _FakeListener();
    socket.setListener(listener);
    await socket.connect();

    socket.send(second(1));
    await socket.flushNow();

    expect(socket.bufferedBytes, 0);
    expect(socket.audioOffset, 1.0, reason: 'the next chunk starts after the refused second');
    expect(socket.isBuffering, isTrue, reason: 'a refusal must not look like a healthy "Listening"');
    expect(listener.errors, isEmpty);

    socket.send(second(2));
    await socket.flushNow();

    expect(provider.receivedCalls.last, second(2), reason: 'the refused audio is not sent a second time');
    expect(socket.isBuffering, isFalse);
  });

  test('a retryable provider failure keeps the audio and the buffering signal', () async {
    final provider = _FakeSttProvider()
      ..enqueueError(const SttProviderFailure(SttFailureKind.retryable, 'http_503', statusCode: 503))
      ..enqueueSuccess(hi);
    final socket = PurePollingSocket(config: clocked(), sttProvider: provider);
    final listener = _FakeListener();
    socket.setListener(listener);
    await socket.connect();

    socket.send(second(1));
    await socket.flushNow();
    expect(socket.bufferedBytes, 200);
    expect(socket.isBuffering, isTrue);
    expect(socket.audioOffset, 0);

    await socket.flushNow();
    expect(provider.receivedCalls, [second(1), second(1)]);
    expect(listener.messages, hasLength(1));
    expect(socket.isBuffering, isFalse);
  });

  test('timer retries back off to one a minute while the provider keeps failing', () {
    fakeAsync((async) {
      final clock = async.getClock(DateTime(2026, 12, 9));
      final provider = _FakeSttProvider()
        ..alwaysThrow(const SttProviderFailure(SttFailureKind.retryable, 'http_503', statusCode: 503));
      final socket = PurePollingSocket(config: clocked(), sttProvider: provider, now: clock.now);
      socket.setListener(_FakeListener());
      socket.connect();
      socket.send(second(1));

      // Attempts land at 5 s, 10 s, 20 s, 40 s, 80 s and 140 s: 5 s doubling to the 60 s ceiling.
      async.elapse(const Duration(seconds: 140));
      expect(provider.receivedCalls, hasLength(6), reason: 'a flush every 5 s would have been 28 requests');
      async.elapse(const Duration(seconds: 59));
      expect(provider.receivedCalls, hasLength(6));
      async.elapse(const Duration(seconds: 1));
      expect(provider.receivedCalls, hasLength(7));
      expect(socket.bufferedBytes, 200, reason: 'the audio is still waiting for the provider');
      socket.stop();
      async.flushMicrotasks();
    });
  });

  test('a wrong key is asked again only once a minute and the audio is kept', () {
    fakeAsync((async) {
      final clock = async.getClock(DateTime(2026, 12, 9));
      final provider = _FakeSttProvider()
        ..alwaysThrow(const SttProviderFailure(SttFailureKind.needsAttention, 'http_401', statusCode: 401));
      final socket = PurePollingSocket(config: clocked(), sttProvider: provider, now: clock.now);
      socket.setListener(_FakeListener());
      socket.connect();
      socket.send(second(1));

      async.elapse(const Duration(seconds: 5));
      expect(provider.receivedCalls, hasLength(1));
      async.elapse(const Duration(seconds: 55));
      expect(provider.receivedCalls, hasLength(1));
      async.elapse(const Duration(seconds: 5));
      expect(provider.receivedCalls, hasLength(2));
      expect(socket.bufferedBytes, 200);
      socket.stop();
      async.flushMicrotasks();
    });
  });

  test('Retry-After is honoured, up to the one-minute ceiling', () {
    fakeAsync((async) {
      final clock = async.getClock(DateTime(2026, 12, 9));
      final provider = _FakeSttProvider()
        ..enqueueError(
          const SttProviderFailure(
            SttFailureKind.retryable,
            'http_429',
            statusCode: 429,
            retryAfter: Duration(seconds: 30),
          ),
        )
        ..enqueueError(
          const SttProviderFailure(
            SttFailureKind.retryable,
            'http_429',
            statusCode: 429,
            retryAfter: Duration(minutes: 10),
          ),
        )
        ..enqueueSuccess(hi);
      final socket = PurePollingSocket(config: clocked(), sttProvider: provider, now: clock.now);
      final listener = _FakeListener();
      socket.setListener(listener);
      socket.connect();
      socket.send(second(1));

      async.elapse(const Duration(seconds: 5)); // first attempt at 5 s, told to wait 30 s
      async.elapse(const Duration(seconds: 25));
      expect(provider.receivedCalls, hasLength(1));
      async.elapse(const Duration(seconds: 5)); // second attempt at 35 s, told to wait 10 min
      expect(provider.receivedCalls, hasLength(2));
      async.elapse(const Duration(seconds: 55));
      expect(provider.receivedCalls, hasLength(2));
      async.elapse(const Duration(seconds: 5)); // third attempt at 95 s: the ceiling, not 10 min
      expect(provider.receivedCalls, hasLength(3));
      expect(listener.messages, hasLength(1));
      socket.stop();
      async.flushMicrotasks();
    });
  });

  test('a backlog goes out oldest first in bounded requests, and disconnect drains it', () async {
    final provider = _FakeSttProvider();
    final socket = PurePollingSocket(
      config: clocked(maxRequestAudio: const Duration(seconds: 2)),
      sttProvider: provider,
    );
    socket.setListener(_FakeListener());
    await socket.connect();

    for (var i = 1; i <= 5; i++) {
      socket.send(second(i));
    }
    await socket.flushNow();
    expect(provider.receivedCalls.single, [...second(1), ...second(2)]);
    expect(socket.bufferedBytes, 600);

    await socket.disconnect();
    expect(provider.receivedCalls, [
      [...second(1), ...second(2)],
      [...second(3), ...second(4)],
      second(5),
    ]);
    expect(socket.bufferedBytes, 0);
  });

  test('a tail too small to send alone rides with the last bounded request', () async {
    final provider = _FakeSttProvider();
    final socket = PurePollingSocket(
      config: AudioPollingConfig(
        bufferDuration: const Duration(seconds: 5),
        minBufferSizeBytes: 250,
        transcoder: RawPcmTranscoder(sampleRate: 100),
        maxRequestAudio: const Duration(seconds: 2),
      ),
      sttProvider: provider,
    );
    socket.setListener(_FakeListener());
    await socket.connect();
    for (var i = 1; i <= 5; i++) {
      socket.send(second(i));
    }

    await socket.disconnect();
    expect(provider.receivedCalls, [
      [...second(1), ...second(2)],
      [...second(3), ...second(4), ...second(5)],
    ]);
    expect(socket.bufferedBytes, 0, reason: 'stop() would discard anything left here');
  });

  test('the timeline moves by the audio sent, not by where the last words ended', () async {
    // Speech in the first second of a three-second request, then quiet. No end time from the provider.
    final provider = _FakeSttProvider()
      ..enqueueSuccess(hi)
      ..enqueueSuccess(SttTranscriptionResult(segments: []))
      ..enqueueSuccess(hi);
    final socket = PurePollingSocket(config: clocked(), sttProvider: provider);
    socket.setListener(_FakeListener());
    await socket.connect();

    for (var i = 1; i <= 3; i++) {
      socket.send(second(i));
    }
    await socket.flushNow();
    expect(socket.audioOffset, 3.0, reason: 'two quiet seconds after the words still passed');

    socket.send(second(4));
    await socket.flushNow();
    expect(socket.audioOffset, 4.0, reason: 'a silent request moves the timeline too');

    socket.send(second(5));
    await socket.flushNow();
    expect(socket.audioOffset, 5.0);
  });

  test('the cap holds while a slow provider is still succeeding, and the timeline keeps the dropped time', () {
    fakeAsync((async) {
      final provider = _HangingSttProvider();
      final socket = PurePollingSocket(
        config: AudioPollingConfig(
          bufferDuration: const Duration(minutes: 10),
          minBufferSizeBytes: 1,
          maxBufferBytes: 600,
          transcoder: RawPcmTranscoder(sampleRate: 100),
        ),
        sttProvider: provider,
      );
      socket.setListener(_FakeListener());
      socket.connect();
      async.flushMicrotasks();
      socket.send(second(1));
      socket.flushNow();
      expect(provider.calls, 1);

      // No failure: only the request is slow. The buffer must still stay under the cap.
      for (var i = 2; i <= 6; i++) {
        socket.send(second(i));
      }
      expect(socket.bufferedBytes, 600);
      expect(socket.audioOffset, 2.0, reason: 'seconds 2 and 3 were dropped');

      provider.pending.complete(SttTranscriptionResult(segments: [SttSegment(text: 'hi', start: 0, end: 1)]));
      async.flushMicrotasks();
      expect(socket.audioOffset, 3.0, reason: 'one second sent plus two dropped');

      provider.hang = false;
      socket.flushNow();
      async.flushMicrotasks();
      expect(provider.lastAudio!.first, 4, reason: 'the oldest audio kept is second 4');
      expect(socket.audioOffset, 6.0);
      socket.stop();
      async.flushMicrotasks();
    });
  });

  test('a request that fails after the cap dropped newer audio is dropped too, not resent out of time', () {
    fakeAsync((async) {
      final provider = _HangingSttProvider();
      final socket = PurePollingSocket(
        config: AudioPollingConfig(
          bufferDuration: const Duration(minutes: 10),
          minBufferSizeBytes: 1,
          maxBufferBytes: 600,
          transcoder: RawPcmTranscoder(sampleRate: 100),
        ),
        sttProvider: provider,
      );
      socket.setListener(_FakeListener());
      socket.connect();
      async.flushMicrotasks();
      socket.send(second(1));
      socket.flushNow();
      for (var i = 2; i <= 6; i++) {
        socket.send(second(i));
      }

      provider.pending.completeError(TimeoutException('native work cancelled'));
      async.flushMicrotasks();
      expect(socket.bufferedBytes, 600, reason: 'the failed older request is not kept for a retry');
      expect(socket.audioOffset, 3.0);

      provider.hang = false;
      socket.flushNow();
      async.flushMicrotasks();
      expect(provider.calls, 2);
      expect(provider.lastAudio!.first, 4);
      socket.stop();
      async.flushMicrotasks();
    });
  });

  test('a retry sends the bytes of the failed request, not a second transcode of its frames', () async {
    final transcoder = _CountingTranscoder();
    final provider = _FakeSttProvider()
      ..enqueueError(const SttProviderFailure(SttFailureKind.retryable, 'http_503', statusCode: 503))
      ..enqueueSuccess(hi)
      ..enqueueSuccess(hi);
    final socket = PurePollingSocket(
      config: AudioPollingConfig(minBufferSizeBytes: 1, transcoder: transcoder),
      sttProvider: provider,
    );
    socket.setListener(_FakeListener());
    await socket.connect();

    socket.send(Uint8List.fromList([1, 2]));
    await socket.flushNow();
    socket.send(Uint8List.fromList([3]));
    await socket.flushNow();

    // A stateful decoder (Opus) gives different audio the second time it sees the same frames.
    expect(transcoder.calls, 1, reason: 'the failed request was not decoded again');
    expect(provider.receivedCalls, [
      [1, 2, 1],
      [1, 2, 1],
    ]);

    await socket.flushNow();
    expect(transcoder.calls, 2);
    expect(provider.receivedCalls.last, [3, 2]);
    expect(socket.bufferedBytes, 0);
  });

  test('disconnect stops draining at the first failure instead of looping', () async {
    final provider = _FakeSttProvider()..alwaysThrow(Exception('still down'));
    final socket = PurePollingSocket(
      config: clocked(maxRequestAudio: const Duration(seconds: 1)),
      sttProvider: provider,
    );
    socket.setListener(_FakeListener());
    await socket.connect();
    socket.send(second(1));
    socket.send(second(2));

    await socket.disconnect();
    expect(provider.receivedCalls, hasLength(1));
  });

  test('aggregates on-device usage once per completed live session', () async {
    final events = <RegisteredEvent>[];
    final provider = _FakeSttProvider()
      ..enqueueSuccess(SttTranscriptionResult(segments: [
        SttSegment(text: 'one', start: 0, end: 1),
        SttSegment(text: 'two', start: 1, end: 2),
      ], audioEndSeconds: 2.5))
      ..enqueueSuccess(
          SttTranscriptionResult(segments: [SttSegment(text: 'three', start: 2.5, end: 5)], audioEndSeconds: 5.5));
    final socket = PurePollingSocket(
      config: const AudioPollingConfig(minBufferSizeBytes: 1),
      sttProvider: provider,
      onDeviceUsage: OnDeviceUsageTracker(route: OnDeviceUsageRoute.allowance, emit: events.add),
    );
    socket.setListener(_FakeListener());
    await socket.connect();

    socket.send(Uint8List.fromList([1]));
    await socket.flushNow();
    socket.send(Uint8List.fromList([2]));
    await socket.flushNow();
    expect(events, isEmpty);

    await socket.disconnect();
    await socket.stop();
    expect(events, hasLength(1));
    final usage = events.single as OnDeviceTranscriptionUsed;
    expect(usage.properties, {'route': 'allowance', 'audio_ms': 5500, 'segment_count': 3});
  });

  test('trims the oldest buffered audio once past the configured cap', () async {
    final provider = _FakeSttProvider()..alwaysThrow(Exception('still down'));

    final socket = PurePollingSocket(
      config: const AudioPollingConfig(minBufferSizeBytes: 1, maxBufferBytes: 5),
      sttProvider: provider,
    );
    socket.setListener(_FakeListener());
    await socket.connect();

    for (final byte in [1, 2, 3, 4, 5, 6, 7]) {
      socket.send(Uint8List.fromList([byte]));
      await socket.flushNow();
    }

    expect(socket.bufferedBytes, lessThanOrEqualTo(5));
    // Newest audio survives; oldest was dropped.
    expect(provider.receivedCalls.last.last, 7);
  });
}

/// Stands in for a stateful decoder: its output carries how many times it has been called.
class _CountingTranscoder implements IAudioTranscoder {
  int calls = 0;

  @override
  Uint8List transcodeFrames(List<Uint8List> frames) {
    calls++;
    return Uint8List.fromList([for (final frame in frames) ...frame, calls]);
  }

  @override
  Uint8List transcode(Uint8List audioData) => transcodeFrames([audioData]);

  @override
  String get outputFormat => 'test';

  @override
  String get mimeType => 'audio/test';

  @override
  String get fileExtension => 'test';
}

/// Never completes while [hang] is true; answers with a fixed segment once it is false.
class _HangingSttProvider implements ISttProvider {
  final pending = Completer<SttTranscriptionResult?>();
  bool hang = true;
  int calls = 0;
  List<int>? lastAudio;

  @override
  Future<SttTranscriptionResult?> transcribe(Uint8List audioData, {double audioOffsetSeconds = 0}) {
    calls++;
    lastAudio = audioData.toList();
    if (hang) return pending.future;
    return Future.value(SttTranscriptionResult(segments: [SttSegment(text: 'hi', start: 0, end: 1)]));
  }

  @override
  void dispose() {}
}

class _FakeSttProvider implements ISttProvider {
  final List<List<int>> receivedCalls = [];
  final _behaviors = <Future<SttTranscriptionResult?> Function()>[];
  Future<SttTranscriptionResult?> Function()? _default;

  void enqueueError(Object error) => _behaviors.add(() => Future<SttTranscriptionResult?>.error(error));
  void enqueueSuccess(SttTranscriptionResult result) => _behaviors.add(() async => result);
  void alwaysThrow(Object error) => _default = () => Future<SttTranscriptionResult?>.error(error);

  @override
  Future<SttTranscriptionResult?> transcribe(Uint8List audioData, {double audioOffsetSeconds = 0}) {
    receivedCalls.add(audioData.toList());
    final behavior = _behaviors.isNotEmpty ? _behaviors.removeAt(0) : (_default ?? () async => null);
    return behavior();
  }

  @override
  void dispose() {}
}

class _FakeListener implements IPureSocketListener {
  final List<Object> errors = [];
  final List<int?> closes = [];
  final List<dynamic> messages = [];
  int connects = 0;

  @override
  void onConnected() => connects++;

  @override
  void onMessage(dynamic message) => messages.add(message);

  @override
  void onClosed([int? closeCode]) => closes.add(closeCode);

  @override
  void onError(Object err, StackTrace trace) => errors.add(err);
}
