import 'dart:async';
import 'dart:typed_data';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:omi/models/stt_response_schema.dart';
import 'package:omi/services/sockets/pure_polling.dart';
import 'package:omi/services/sockets/transcription_polling_service.dart';

void main() {
  final audio = Uint8List.fromList([1, 2, 3]);

  SchemaBasedSttProvider providerWith(http.Client client) {
    // Mirrors how the custom STT provider is actually configured
    // (multipart_form is "the real path used for custom STT" per its
    // provider config in stt_provider.dart).
    return SchemaBasedSttProvider(
      apiUrl: 'http://127.0.0.1:8080/inference',
      schema: SttResponseSchema.openAI,
      audioFieldName: 'file',
      requestBodyType: SttRequestBodyType.multipartForm,
      client: client,
    );
  }

  test('retries a multipart request on 5xx and succeeds once the endpoint recovers', () {
    fakeAsync((async) {
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        if (calls < 3) return http.Response('server error', 503);
        return http.Response('{"segments": [{"text": "hi", "start": 0, "end": 1}]}', 200);
      });

      int? segmentCount;
      providerWith(client).transcribe(audio).then((r) => segmentCount = r?.segments.length);

      async.elapse(const Duration(seconds: 10));

      expect(calls, 3);
      expect(segmentCount, 1);
    });
  });

  Future<SttProviderFailure> failureFor(http.Response response) async {
    final client = MockClient((request) async => response);
    try {
      await providerWith(client).transcribe(audio);
    } on SttProviderFailure catch (failure) {
      return failure;
    }
    fail('a failed request must throw: a null result tells polling there was no speech');
  }

  test('a 4xx is sent once and reported as refused audio, never as silence', () {
    fakeAsync((async) {
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        return http.Response('bad request', 400);
      });

      Object? error;
      providerWith(client).transcribe(audio).catchError((Object e) {
        error = e;
        return null;
      });

      async.elapse(const Duration(seconds: 10));

      expect(calls, 1);
      expect(error, isA<SttProviderFailure>());
      expect((error! as SttProviderFailure).kind, SttFailureKind.rejected);
      expect((error! as SttProviderFailure).statusCode, 400);
    });
  });

  test('a 5xx that outlasts the in-call retries is retryable, not silence', () {
    fakeAsync((async) {
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        return http.Response('down', 503);
      });

      Object? error;
      providerWith(client).transcribe(audio).catchError((Object e) {
        error = e;
        return null;
      });

      async.elapse(const Duration(seconds: 10));

      expect(calls, 3);
      expect((error! as SttProviderFailure).kind, SttFailureKind.retryable);
    });
  });

  test('a rate limit is retryable and carries the Retry-After', () async {
    final failure = await failureFor(http.Response('slow down', 429, headers: {'retry-after': '7'}));
    expect(failure.kind, SttFailureKind.retryable);
    expect(failure.retryAfter, const Duration(seconds: 7));
  });

  test('a wrong key or endpoint needs attention', () async {
    for (final status in [401, 402, 403, 404]) {
      final failure = await failureFor(http.Response('no', status));
      expect(failure.kind, SttFailureKind.needsAttention, reason: 'HTTP $status');
    }
  });

  test('a 200 the schema cannot read is refused audio, so it is never sent and billed again', () async {
    final failure = await failureFor(http.Response('<html>not json</html>', 200));
    expect(failure.kind, SttFailureKind.rejected);
    expect(failure.reason, 'unreadable_response');
  });

  test('a failure never carries the response body', () async {
    final failure = await failureFor(http.Response('secret transcript text', 422));
    expect(failure.toString(), isNot(contains('secret')));
  });

  test('gives up after the max attempts and rethrows', () {
    fakeAsync((async) {
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        throw Exception('connection refused');
      });

      Object? error;
      providerWith(client).transcribe(audio).catchError((e) {
        error = e;
        return null;
      });

      async.elapse(const Duration(seconds: 10));

      expect(calls, 3);
      expect(error, isNotNull);
    });
  });

  test('a hanging endpoint fails within its deadline and is not resent in the same call', () {
    fakeAsync((async) {
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        // Never responds: exercises the per-request deadline.
        await Future.delayed(const Duration(minutes: 5));
        return http.Response('{"segments": []}', 200);
      });

      Object? error;
      providerWith(client).transcribe(audio).catchError((e) {
        error = e;
        return null;
      });

      async.elapse(const Duration(seconds: 15));

      // A timed-out upload is not sent again at once (#28560): polling keeps the audio and backs off.
      expect(calls, 1);
      expect(error, isA<TimeoutException>());
    });
  });

  test('a large body that uploads slowly is given the time to finish', () {
    fakeAsync((async) {
      final big = Uint8List(16000 * 2 * 60);
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        // 40s to get through: the old fixed 10s deadline cut this off and sent it again.
        await Future.delayed(const Duration(seconds: 40));
        return http.Response('{"segments": [{"text": "hi", "start": 0, "end": 1}]}', 200);
      });

      int? segmentCount;
      providerWith(client)
          .transcribe(big)
          .then((r) => segmentCount = r?.segments.length, onError: (_) => segmentCount = -1);

      async.elapse(const Duration(seconds: 45));

      expect(calls, 1);
      expect(segmentCount, 1);
    });
  });

  test('Fal gets time to transcribe the full recording even when the request contains only a URL', () {
    fakeAsync((async) {
      final big = Uint8List(16000 * 2 * 60);
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        if (request.url.path.endsWith('/initiate')) {
          return http.Response('{"upload_url":"https://test/upload","file_url":"https://test/audio"}', 200);
        }
        if (request.method == 'PUT') {
          expect(request.bodyBytes, hasLength(big.length));
          return http.Response('', 200);
        }
        expect(request.body, contains('https://test/audio'));
        await Future.delayed(const Duration(seconds: 40));
        return http.Response('{"chunks":[{"text":"hi","timestamp":[0,1]}]}', 200);
      });
      int? segmentCount;
      SchemaBasedSttProvider.falAI(apiKey: 'test', client: client)
          .transcribe(big)
          .then((r) => segmentCount = r?.segments.length, onError: (_) => segmentCount = -1);
      async.elapse(const Duration(seconds: 45));
      expect(calls, 3);
      expect(segmentCount, 1);
    });
  });

  test('even an oversized upload stops at two minutes', () {
    fakeAsync((async) {
      final client = _AbortRecordingClient();
      Object? error;
      providerWith(client).transcribe(Uint8List(4 * 1024 * 1024)).catchError((e) {
        error = e;
        return null;
      });
      async.elapse(const Duration(seconds: 119));
      expect(client.aborted, 0);
      async.elapse(const Duration(seconds: 1));
      expect(client.sent, 1);
      expect(client.aborted, 1);
      expect(error, isA<TimeoutException>());
    });
  });

  for (final type in SttRequestBodyType.values) {
    test('a request past its deadline is aborted, not left uploading ($type)', () {
      fakeAsync((async) {
        final client = _AbortRecordingClient();
        final provider = SchemaBasedSttProvider(
          apiUrl: 'http://127.0.0.1:8080/inference',
          schema: SttResponseSchema.openAI,
          requestBodyType: type,
          jsonBodyBuilder: (audio) => {'audio': audio},
          client: client,
        );

        Object? error;
        provider.transcribe(audio).catchError((e) {
          error = e;
          return null;
        });

        async.elapse(const Duration(seconds: 15));

        expect(client.sent, 1);
        expect(client.aborted, 1);
        expect(error, isA<TimeoutException>());
      });
    });
  }
}

/// Never answers on its own; records each request whose abort trigger fires, as IOClient would
/// on a real socket.
class _AbortRecordingClient extends http.BaseClient {
  int sent = 0;
  int aborted = 0;

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    sent++;
    await request.finalize().drain<void>();
    final trigger = request is http.Abortable ? request.abortTrigger : null;
    final hang = Completer<http.StreamedResponse>();
    trigger?.then((_) {
      aborted++;
      if (!hang.isCompleted) hang.completeError(http.RequestAbortedException(request.url));
    });
    return hang.future;
  }
}
