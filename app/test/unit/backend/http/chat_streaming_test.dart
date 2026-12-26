import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/messages.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/http/streaming_error.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/services/conversation_summary_stream.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

void main() {
  const messagesUrl = 'http://127.0.0.1:9/v2/messages';
  const recapProof = (
    trigger: LiveRecapTrigger.firstOpen,
    requestId: '89abcde0-0000-4000-8000-000000000000',
    intervalId: 'deafbee0-0000-4000-8000-000000000000',
  );

  setUpAll(() async {
    Env.init(const _EnvFields());
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  http.StreamedResponse sse(List<String> frames, {int status = 200}) {
    final body = frames.map((f) => '$f\n\n').join();
    return http.StreamedResponse(Stream.value(utf8.encode(body)), status);
  }

  ApiStreamingSeams seams(
    Future<http.StreamedResponse> Function(http.BaseRequest request) transport, {
    AuthService? auth,
    Future<Map<String, String>> Function()? headers,
  }) {
    return ApiStreamingSeams(
      transport: transport,
      headers: (request) async => await headers?.call() ?? const <String, String>{'Authorization': 'Bearer token'},
      auth: auth,
    );
  }

  test('live catch-up 404 never falls back to the final-summary endpoint', () async {
    final requests = <http.BaseRequest>[];
    final transport = ApiStreamingSeams(
      headers: (request) async => {...request.headers, 'Authorization': 'Bearer token'},
      transport: (request) async {
        requests.add(request);
        return sse(const [], status: 404);
      },
    );
    expect(
      await streamConversationSummary('conversation', recap: recapProof, canDispatch: () => true, seams: transport)
          .toList(),
      [isA<SummaryFailed>()],
    );
    expect(requests.map((request) => request.url.path), [
      '/v1/conversations/conversation/summary/live-catchup/stream',
    ]);
    await streamConversationSummary('conversation', seams: transport).toList();
    expect(requests.last.url.path, '/v1/conversations/conversation/summary/stream');
    expect(requests.last.headers['X-Omi-Recording-Detail'], '1');
  });

  test('live recap sends proof once per logical request and recognizes only typed denial', () async {
    final requests = <http.BaseRequest>[];
    const recap = (
      trigger: LiveRecapTrigger.timedRefresh,
      requestId: '89abcde0-0000-4000-8000-000000000000',
      intervalId: 'deafbee0-0000-4000-8000-000000000000',
    );
    final auth = AuthService.forTesting(tokenGateway: _Gateway(), refreshDelay: (_) async {});
    final transport = ApiStreamingSeams(
      headers: (request) async => {...request.headers, 'Authorization': 'Bearer token'},
      auth: auth,
      transport: (request) async {
        requests.add(request);
        return requests.length == 1
            ? sse(const [], status: 401)
            : http.StreamedResponse(
                Stream.value(utf8.encode('{"detail":"live_recap_unavailable"}')),
                404,
              );
      },
    );
    final events =
        await streamConversationSummary('conversation', recap: recap, canDispatch: () => true, seams: transport)
            .toList();
    expect(events.single, isA<SummaryFailed>().having((e) => e.detail, 'detail', 'live_recap_unavailable'));
    expect(requests, hasLength(2));
    for (final request in requests) {
      expect(request.headers['X-Omi-Recap-Trigger'], 'timed_refresh');
      expect(request.headers['X-Omi-Recap-Request'], recap.requestId);
      expect(request.headers['X-Omi-Recap-Interval'], recap.intervalId);
      expect(request.headers['X-Omi-Recap-Foreground'], 'true');
      expect(request.headers['X-Omi-Recap-Speech-Eligible'], 'true');
    }
  });

  test('live catch-up refuses stale dispatch after asynchronous header preparation', () async {
    var stillCurrent = true;
    var sends = 0;
    final transport = seams(
      (request) async {
        sends++;
        return sse(const [], status: 404);
      },
      headers: () async {
        stillCurrent = false;
        return const {'Authorization': 'Bearer stale'};
      },
    );
    expect(
      await streamConversationSummary(
        'conversation',
        recap: recapProof,
        seams: transport,
        canDispatch: () => stillCurrent,
      ).toList(),
      [isA<SummaryFailed>()],
    );
    expect(sends, 0);
  });

  test('live catch-up refuses an authenticated replay after the target changes', () async {
    final auth = AuthService.forTesting(tokenGateway: _Gateway(), refreshDelay: (_) async {});
    var stillCurrent = true;
    var headersRead = 0;
    var sends = 0;
    final transport = seams(
      (request) async {
        sends++;
        return sse(const [], status: 401);
      },
      auth: auth,
      headers: () async {
        headersRead++;
        if (headersRead == 2) stillCurrent = false;
        return const {'Authorization': 'Bearer token'};
      },
    );
    expect(
      await streamConversationSummary(
        'conversation',
        recap: recapProof,
        seams: transport,
        canDispatch: () => stillCurrent,
      ).toList(),
      [isA<SummaryFailed>()],
    );
    expect(headersRead, 2);
    expect(sends, 1);
  });

  test('401 then refreshed replay delivers the response frames', () async {
    final service = AuthService.forTesting(tokenGateway: _Gateway(), refreshDelay: (_) async {});
    var sends = 0;
    final chunks = await makeStreamingApiCall(
      url: messagesUrl,
      seams: seams((request) async {
        sends++;
        return sends == 1 ? sse(const [], status: 401) : sse(const ['data: hello', 'done: e30=']);
      }, auth: service),
    ).toList();

    expect(sends, 2);
    expect(chunks, ['data: hello', 'done: e30=']);
  });

  test('a final 401 after refresh is a notSignedIn failure', () async {
    final service = AuthService.forTesting(tokenGateway: _Gateway(), refreshDelay: (_) async {});
    await expectLater(
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async => sse(const [], status: 401), auth: service),
      ).toList(),
      throwsA(
        isA<ChatStreamException>()
            .having((e) => e.kind, 'kind', ChatStreamFailureClass.notSignedIn)
            .having((e) => e.statusCode, 'statusCode', 401),
      ),
    );
  });

  test('a 401 with a transient refresh failure is offline: one send, no session expiry', () async {
    fakeAsync((async) {
      final service = AuthService.forTesting(
        tokenGateway: _Gateway(transient: true),
        refreshDelay: (_) async {},
      );
      final expired = <AuthSessionExpiredEvent>[];
      final sub = service.sessionExpiredEvents.listen(expired.add);
      addTearDown(sub.cancel);

      var sends = 0;
      Object? error;
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async {
          sends++;
          return sse(const [], status: 401);
        }, auth: service),
      ).listen((_) {}, onError: (e) => error = e);
      async.flushTimers();
      async.flushMicrotasks();

      expect(sends, 1);
      expect(error, isA<ChatStreamException>().having((e) => e.kind, 'kind', ChatStreamFailureClass.offline));
      expect(expired, isEmpty);
    });
  });

  test('a 503 is a classified server failure with its status', () async {
    await expectLater(
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async => sse(const [], status: 503)),
      ).toList(),
      throwsA(
        isA<ChatStreamException>()
            .having((e) => e.kind, 'kind', ChatStreamFailureClass.server)
            .having((e) => e.statusCode, 'statusCode', 503),
      ),
    );
  });

  test('a stalled error body hits the setup bound instead of hanging', () async {
    Object? error;
    fakeAsync((async) {
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async => http.StreamedResponse(StreamController<List<int>>().stream, 503)),
      ).listen((_) {}, onError: (e) => error = e);
      async.elapse(const Duration(seconds: 130));
    });
    await pumpEventQueue();

    expect(error, isA<ChatStreamException>().having((e) => e.kind, 'kind', ChatStreamFailureClass.timeout));
  });

  test('an early body disconnect still reports the HTTP status', () async {
    final cut = Stream<List<int>>.error(const SocketException('reset'));
    await expectLater(
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async => http.StreamedResponse(cut, 503)),
      ).toList(),
      throwsA(
        isA<ChatStreamException>()
            .having((e) => e.kind, 'kind', ChatStreamFailureClass.server)
            .having((e) => e.statusCode, 'statusCode', 503),
      ),
    );
  });

  test('402 keeps its legacy quota frame instead of throwing', () async {
    final chunks = await makeStreamingApiCall(
      url: messagesUrl,
      seams: seams((request) async => sse(const [], status: 402)),
    ).toList();

    expect(chunks, hasLength(1));
    expect(chunks.single, startsWith('error:402:'));
  });

  test('402 surfaces to the chat parser as a quota_exceeded error chunk even with a bad body', () async {
    for (final body in ['{}', 'not-json']) {
      final chunks = await sendMessageStreamServer(
        'hi',
        seams: seams((request) async => http.StreamedResponse(Stream.value(utf8.encode(body)), 402)),
      ).toList();

      expect(chunks, hasLength(1), reason: body);
      expect(chunks.single.type, MessageChunkType.error);
      expect(chunks.single.errorCode, 'quota_exceeded');
    }
  });

  test('sendMessageStreamServer opts into the typed chat failure protocol header', () async {
    Map<String, String>? sentHeaders;
    await sendMessageStreamServer(
      'hi',
      seams: ApiStreamingSeams(
        transport: (request) async {
          sentHeaders = request.headers;
          return sse(const []);
        },
        headers: (request) async => <String, String>{'Authorization': 'Bearer token', ...request.headers},
      ),
    ).toList();

    expect(sentHeaders?['X-Omi-Chat-Failure-Protocol'], '1');
  });

  test('heartbeat comments reach the parser as no frames before done', () async {
    final chunks = await sendMessageStreamServer(
      'hi',
      seams: seams((request) async => http.StreamedResponse(Stream.value(utf8.encode(': hb\n\n\n\n')), 200)),
    ).toList();

    expect(chunks, isEmpty);
  });

  test('a socket failure is classified offline', () async {
    await expectLater(
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async => throw const SocketException('no route')),
      ).toList(),
      throwsA(isA<ChatStreamException>().having((e) => e.kind, 'kind', ChatStreamFailureClass.offline)),
    );
  });

  test('an idle gap between frames is classified timeout', () async {
    Object? error;
    fakeAsync((async) {
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async => http.StreamedResponse(StreamController<List<int>>().stream, 200)),
      ).listen((_) {}, onError: (e) => error = e);
      async.elapse(const Duration(seconds: 130));
    });
    await pumpEventQueue();

    expect(error, isA<ChatStreamException>().having((e) => e.kind, 'kind', ChatStreamFailureClass.timeout));
  });

  test('heartbeat comments under the total budget keep a long stream alive', () async {
    final chunks = <String>[];
    Object? error;
    fakeAsync((async) {
      final controller = StreamController<List<int>>();
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async => http.StreamedResponse(controller.stream, 200)),
      ).listen(chunks.add, onError: (e) => error = e);

      for (var i = 0; i < 8; i++) {
        controller.add(utf8.encode(': hb\n\n'));
        async.elapse(const Duration(seconds: 20));
      }
      controller.add(utf8.encode('data: tail\n\n'));
      async.flushMicrotasks();
    });
    await pumpEventQueue();

    expect(error, isNull);
    expect(chunks.last, 'data: tail');
    expect(chunks.length, 9);
  });

  test('the stream terminates cleanly when the body closes', () async {
    final controller = StreamController<List<int>>();
    final expectation = expectLater(
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async => http.StreamedResponse(controller.stream, 200)),
      ),
      emitsInOrder([': hb', 'data: tail', emitsDone]),
    );
    controller.add(utf8.encode(': hb\n\n'));
    await pumpEventQueue();
    controller.add(utf8.encode('data: tail\n\n'));
    await pumpEventQueue();
    await controller.close();
    await expectation.timeout(const Duration(seconds: 5));
  });

  test('the stream total bound trips even while frames keep arriving', () async {
    Object? error;
    fakeAsync((async) {
      final controller = StreamController<List<int>>();
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams((request) async => http.StreamedResponse(controller.stream, 200)),
      ).listen((_) {}, onError: (e) => error = e);

      for (var i = 0; i < 25; i++) {
        controller.add(utf8.encode(': hb\n\n'));
        async.elapse(const Duration(seconds: 10));
      }
    });
    await pumpEventQueue();

    expect(error, isA<ChatStreamException>().having((e) => e.kind, 'kind', ChatStreamFailureClass.timeout));
  });

  test('a terminal auth failure before send is notSignedIn', () async {
    await expectLater(
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams(
          (request) async => sse(const ['data: hi']),
          headers: () async => throw AuthTokenUnavailableException(const AuthTokenMissingUser()),
        ),
      ).toList(),
      throwsA(isA<ChatStreamException>().having((e) => e.kind, 'kind', ChatStreamFailureClass.notSignedIn)),
    );
  });

  test('a transient auth failure before send is offline, never sign-out', () async {
    await expectLater(
      makeStreamingApiCall(
        url: messagesUrl,
        seams: seams(
          (request) async => sse(const ['data: hi']),
          headers: () async =>
              throw AuthTokenUnavailableException(const AuthTokenTransientFailure(failureClass: 'network')),
        ),
      ).toList(),
      throwsA(isA<ChatStreamException>().having((e) => e.kind, 'kind', ChatStreamFailureClass.offline)),
    );
  });

  test('multipart streaming surfaces the same classified failures', () async {
    final file = File('${Directory.systemTemp.path}/omi-chat-stream-test.txt');
    await file.writeAsString('test');
    addTearDown(() => file.delete().ignore());

    await expectLater(
      makeMultipartStreamingApiCall(
        url: '${Env.apiBaseUrl}v2/voice-messages',
        files: [file],
        seams: seams((request) async => sse(const [], status: 500)),
      ).toList(),
      throwsA(
        isA<ChatStreamException>()
            .having((e) => e.kind, 'kind', ChatStreamFailureClass.server)
            .having((e) => e.statusCode, 'statusCode', 500),
      ),
    );
  });

  group('a voice question bound to an account', () {
    late File file;
    late _Accounts accounts;
    late AuthService auth;
    late AuthSessionSnapshot owner;
    final tokens = <String?>[];

    setUpAll(PlatformManager.initializeForLocalHarness);

    setUp(() async {
      file = File('${Directory.systemTemp.path}/omi-voice-owner-test.bin')..writeAsStringSync('voice');
      accounts = _Accounts();
      auth = AuthService.forTesting(tokenGateway: accounts, refreshDelay: (_) async {});
      owner = auth.captureSessionSnapshot()!;
      tokens.clear();
      SharedPreferencesUtil().authToken = 'stale-token-of-another-account';
      SharedPreferencesUtil().tokenExpirationTime = DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch;
    });
    tearDown(() => file.delete().ignore());

    void switchAccount() {
      accounts.uid = 'account-b';
      auth.handleAuthUserChanged('account-b');
    }

    Future<List<ServerMessageChunk>> send(Future<http.StreamedResponse> Function() answer,
            {void Function(bool leaving)? onDispatch, bool connects = true}) =>
        sendVoiceMessageStreamServer(
          [file],
          session: owner,
          onDispatch: onDispatch,
          seams: ApiStreamingSeams(
            auth: auth,
            transport: (request) async {
              tokens.add(request.headers['Authorization']);
              if (connects) await request.finalize().drain<void>();
              return answer();
            },
          ),
        ).toList();

    Matcher failsWith({required bool notSent}) =>
        throwsA(isA<ChatStreamException>().having((e) => e.notSent, 'notSent', notSent));

    test('says when it leaves the phone, after its sign-in and file are ready, and when it is refused', () async {
      final steps = <String>[];
      final statuses = [401, 200];
      accounts.beforeRefresh = () => steps.add('sign-in');
      await send(() async {
        steps.add('sent');
        return sse(const [], status: statuses.removeAt(0));
      }, onDispatch: (leaving) => steps.add(leaving ? 'leaves' : 'refused'));
      expect(steps.where((step) => step != 'sign-in'), ['leaves', 'sent', 'refused', 'leaves', 'sent']);
      expect(steps.first, 'sign-in');
    });

    test('is not sent when that cannot be written down', () async {
      var received = false;
      await expectLater(
          send(() async {
            received = true;
            return sse(const []);
          }, onDispatch: (_) => throw const FileSystemException('full')),
          failsWith(notSent: true));
      expect(received, isFalse);
    });

    /// The app's HTTP client. The test binding would answer every request itself.
    Future<http.StreamedResponse> connect(http.BaseRequest request) =>
        HttpOverrides.runWithHttpOverrides(() => IOClient(HttpClient()).send(request), _RealConnections());

    test('over a real connection leaves once, whole, and brings its answer', () async {
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => server.close(force: true));
      final bodies = <String>[];
      server.listen((request) async {
        bodies.add(await latin1.decodeStream(request));
        request.response.write('data: Hello\n\n');
        await request.response.close();
      });
      final steps = <bool>[];
      final chunks = await makeMultipartStreamingApiCall(
        url: 'http://127.0.0.1:${server.port}/',
        files: [file],
        seams: seams(connect),
        onDispatch: steps.add,
      ).toList();
      expect(chunks, ['data: Hello']);
      expect(steps, [true]);
      expect(bodies.single, contains('voice'));
    });

    test('over a real connection does not leave when the server cannot be reached', () async {
      final server = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
      final port = server.port;
      await server.close();
      final steps = <bool>[];
      await expectLater(
        makeMultipartStreamingApiCall(
          url: 'http://127.0.0.1:$port/',
          files: [file],
          seams: seams(connect),
          onDispatch: steps.add,
        ).toList(),
        failsWith(notSent: true),
      );
      expect(steps, isEmpty);
    });

    test('over a real connection stops before its body when that cannot be written down', () async {
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => server.close(force: true));
      var received = 0;
      server.listen((request) => request.listen((bytes) => received += bytes.length, onError: (Object _) {}));
      await expectLater(
        makeMultipartStreamingApiCall(
          url: 'http://127.0.0.1:${server.port}/',
          files: [file],
          seams: seams(connect),
          onDispatch: (_) => throw const FileSystemException('full'),
        ).toList(),
        failsWith(notSent: true),
      );
      await Future<void>.delayed(const Duration(milliseconds: 50));
      expect(received, 0);
    });

    test('does not leave once the time for its set-up is over', () {
      fakeAsync((time) {
        Object? failure;
        final steps = <bool>[];
        makeMultipartStreamingApiCall(
          url: 'http://127.0.0.1:9/',
          files: const [],
          fields: const {'source': 'pendant'},
          seams: seams((request) async {
            await Future<void>.delayed(const Duration(seconds: 2)); // connecting
            await request.finalize().drain<void>();
            return sse(const []);
          }, headers: () async {
            await Future<void>.delayed(ApiClient.streamSetupTimeout - const Duration(seconds: 1));
            return const {};
          }),
          onDispatch: steps.add,
        ).listen(null, onError: (Object error) => failure = error);
        time.elapse(ApiClient.streamSetupTimeout * 2);
        expect(failure, isA<ChatStreamException>().having((e) => e.notSent, 'notSent', isTrue));
        expect(steps, isEmpty);
      });
    });

    test('goes out with that account token, again after a 401', () async {
      final statuses = [401, 200];
      await send(() async => sse(const [], status: statuses.removeAt(0)));
      expect(tokens, ['Bearer token-of-account-a', 'Bearer token-of-account-a']);
    });

    String validTokenOf(String account) {
      String part(Map<String, Object> json) => base64Url.encode(utf8.encode(jsonEncode(json))).replaceAll('=', '');
      final expiry = DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch ~/ 1000;
      return '${part({'alg': 'RS256'})}.${part({'sub': account, 'exp': expiry})}.signature';
    }

    test("never goes out with another account's cached sign-in", () async {
      SharedPreferencesUtil().authToken = validTokenOf('account-b');
      accounts.failure = StateError('offline');
      await expectLater(send(() async => sse(const [])), failsWith(notSent: true));
      expect(tokens, isEmpty);
      accounts.failure = null;
      await send(() async => sse(const []));
      expect(tokens, ['Bearer token-of-account-a']);
    });

    test('is not sent again with a cached sign-in when the refresh after a 401 fails', () async {
      await expectLater(
        send(() async {
          SharedPreferencesUtil().authToken = validTokenOf('account-b');
          accounts.failure = StateError('offline');
          return sse(const [], status: 401);
        }),
        failsWith(notSent: true),
      );
      expect(tokens, ['Bearer token-of-account-a']);
    });

    test('goes out at once with its own cached sign-in, but not after the account changed', () async {
      final cached = SharedPreferencesUtil().authToken = validTokenOf('account-a');
      accounts.beforeRefresh = () => fail('nothing to refresh');
      await send(() async => sse(const []));
      expect(tokens, ['Bearer $cached']);
      accounts.beforeRefresh = null;
      switchAccount();
      await expectLater(send(() async => sse(const [])), failsWith(notSent: true));
      expect(tokens, hasLength(1));
    });

    test('is not sent when the account changes while the sign-in is refreshed', () async {
      accounts.beforeRefresh = switchAccount;
      await expectLater(send(() async => sse(const [])), failsWith(notSent: true));
      expect(tokens, isEmpty);
    });

    test('is not sent again as the next account when the account changes during the upload', () async {
      await expectLater(
        send(() async {
          switchAccount();
          return sse(const [], status: 401);
        }),
        failsWith(notSent: true),
      );
      expect(tokens, ['Bearer token-of-account-a']);
      expect(accounts.signOuts, 0, reason: 'the next account stays signed in');
    });

    test('yields no answer when the account changes during the upload', () async {
      await expectLater(
        send(() async {
          switchAccount();
          return sse(['data: private answer']);
        }),
        failsWith(notSent: false),
      );
    });

    test('is safe to send again only when the server certainly did not take it', () async {
      Future<void> check(Future<http.StreamedResponse> Function() answer, bool notSent, {bool connects = true}) =>
          expectLater(send(answer, connects: connects), failsWith(notSent: notSent));
      await check(() async => sse(const [], status: 401), true);
      auth.markAuthenticatedUser('account-a'); // the refused token ended that session
      owner = auth.captureSessionSnapshot()!;
      await check(() async => sse(const [], status: 429), true);
      await check(() async => throw const SocketException('Connection reset by peer'), true, connects: false);
      await check(() async => throw http.RequestAbortedException(), true, connects: false);
      await check(() async => sse(const [], status: 500), false);
      await check(() async => throw const SocketException('Connection reset by peer'), false);
      await check(() async => throw TimeoutException('no headers'), false);
      await check(
        () async => http.StreamedResponse(Stream.error(http.ClientException('Connection closed')), 200),
        false,
      );
    });
  });
}

class _RealConnections extends HttpOverrides {}

final class _Accounts implements AuthTokenGateway {
  String uid = 'account-a';
  void Function()? beforeRefresh;
  Object? failure;
  int signOuts = 0;

  @override
  AuthUserSnapshot? get currentUser => AuthUserSnapshot(uid: uid);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    beforeRefresh?.call();
    if (failure case final failure?) throw failure;
    return RefreshedAuthToken(token: 'token-of-$uid', expirationTime: DateTime.now().add(const Duration(hours: 1)));
  }

  @override
  Future<void> signOut() async => signOuts++;
}

final class _Gateway implements AuthTokenGateway {
  _Gateway({this.transient = false});

  final bool transient;

  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: 'test-user');

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    if (transient) throw StateError('transient network failure');
    return RefreshedAuthToken(token: 'fresh-token', expirationTime: DateTime.now().add(const Duration(hours: 1)));
  }

  @override
  Future<void> signOut() async {}
}

final class _EnvFields implements EnvFields {
  const _EnvFields();

  @override
  String? get apiBaseUrl => 'http://127.0.0.1:9/';

  @override
  String? get googleClientId => null;

  @override
  String? get googleClientSecret => null;

  @override
  String? get intercomAppId => null;

  @override
  String? get intercomIOSApiKey => null;

  @override
  String? get intercomAndroidApiKey => null;

  @override
  String? get posthogApiKey => null;

  @override
  bool? get useAuthCustomToken => false;

  @override
  bool? get useWebAuth => false;
}
