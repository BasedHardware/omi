import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/http/streaming_error.dart';
import 'package:omi/backend/http/clock_skew_detector.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/storefront_region.dart';

Future<String> simulateGetAuthHeader({required bool isSignedIn, required String token}) async {
  if (token.isEmpty && isSignedIn) {
    throw AuthTokenUnavailableException(const AuthTokenMissingToken());
  }
  return 'Bearer $token';
}

Future<Map<String, String>> simulateBuildHeaders({required Future<String> Function() getAuthHeader}) async {
  final headers = <String, String>{};
  // Mirrors buildHeaders(): auth failure aborts header construction so no
  // authenticated request can degrade into anonymous traffic.
  headers['Authorization'] = await getAuthHeader();
  return headers;
}

void main() {
  final env = _TestEnvFields();

  setUpAll(() async {
    Env.init(env);
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await PlatformManager.initializeServices();
  });

  test('announces lossless plan decoding without requiring an auth token', () async {
    final headers = await buildHeaders(requireAuthCheck: false);
    expect(headers['X-Omi-Plan-Identity'], '1');
    expect(headers['X-App-Version'], '1.0.0+1');
  });

  group('storefront region header', () {
    tearDown(resetPlayStorefrontRegion);

    test('Android sends Play\'s billing country once read', () async {
      debugUsesPlayRegion = true;
      await loadPlayStorefrontRegion(read: () async => 'gb');
      final headers = await buildHeaders(requireAuthCheck: false);
      expect(headers[storefrontRegionHeader], 'GB');
    });

    test('Android sends no region, never the locale, while Play has not answered, and retries', () async {
      debugUsesPlayRegion = true;
      var reads = 0;
      await loadPlayStorefrontRegion(read: () async {
        reads++;
        throw StateError('no Play');
      });
      expect((await buildHeaders(requireAuthCheck: false)).containsKey(storefrontRegionHeader), isFalse);
      await loadPlayStorefrontRegion(read: () async {
        reads++;
        return '';
      });
      expect(storefrontRegion(), isNull);
      await loadPlayStorefrontRegion(read: () async {
        reads++;
        return 'JP';
      });
      expect(reads, 3);
      expect(storefrontRegion(), 'JP');
    });

    test('Android reads Play once after a success', () async {
      debugUsesPlayRegion = true;
      var reads = 0;
      Future<String> read() async {
        reads++;
        return 'DE';
      }

      await loadPlayStorefrontRegion(read: read);
      await loadPlayStorefrontRegion(read: read);
      expect(reads, 1);
    });

    test('other platforms send the locale region and never ask Play', () async {
      debugUsesPlayRegion = false;
      await loadPlayStorefrontRegion(read: () async => fail('Play must not be read'));
      final headers = await buildHeaders(requireAuthCheck: false);
      expect(headers[storefrontRegionHeader], deviceStorefrontRegion());
    });
  });

  group('auth header guards', () {
    test('throws AuthTokenUnavailableException when signed in and token missing', () async {
      expect(() => simulateGetAuthHeader(isSignedIn: true, token: ''), throwsA(isA<AuthTokenUnavailableException>()));
    });

    test('header construction propagates AuthTokenUnavailableException instead of omitting auth', () async {
      expect(
        () => simulateBuildHeaders(getAuthHeader: () => simulateGetAuthHeader(isSignedIn: true, token: '')),
        throwsA(isA<AuthTokenUnavailableException>()),
      );
    });

    test('includes Authorization header on happy path', () async {
      final headers = await simulateBuildHeaders(
        getAuthHeader: () => simulateGetAuthHeader(isSignedIn: true, token: 'fresh-token'),
      );

      expect(headers['Authorization'], equals('Bearer fresh-token'));
    });

    test('snapshot refresh transient failure reuses a still-valid stored token', () async {
      final service = AuthService.forTesting(
        tokenGateway: _SnapshotAuthTokenGateway(onRefresh: () => throw StateError('temporary outage')),
        refreshDelay: (_) async {},
      );
      final snapshot = service.captureSessionSnapshot()!;
      final storedToken = _tokenWithExpiry(DateTime.now().add(const Duration(hours: 1)));
      SharedPreferencesUtil().authToken = storedToken;
      http.Request? sentRequest;

      final response = await makeRawApiCall(
        url: 'https://api.omi.me/v1/users/me/export',
        method: 'GET',
        sessionSnapshot: snapshot,
        authService: service,
        sendStreaming: (request) async {
          sentRequest = request;
          return http.StreamedResponse(const Stream<List<int>>.empty(), HttpStatus.ok);
        },
      );

      expect(response.statusCode, HttpStatus.ok);
      expect(sentRequest?.headers['Authorization'], 'Bearer $storedToken');
    });

    test("any request uses a stored token only when it is the signed-in account's", () async {
      final gateway = _SnapshotAuthTokenGateway(onRefresh: () => throw StateError('temporary outage'));
      final service = AuthService.forTesting(tokenGateway: gateway, refreshDelay: (_) async {});
      final inAnHour = DateTime.now().add(const Duration(hours: 1));
      SharedPreferencesUtil().tokenExpirationTime = inAnHour.millisecondsSinceEpoch;

      final own = SharedPreferencesUtil().authToken = _tokenWithExpiry(inAnHour);
      expect(await getAuthHeader(authService: service), 'Bearer $own');
      expect(gateway.refreshCalls, 0);

      for (final stored in [_tokenWithExpiry(inAnHour, account: 'different-user'), 'unreadable']) {
        for (final session in [null, service.captureSessionSnapshot()!]) {
          SharedPreferencesUtil().authToken = stored;
          await expectLater(getAuthHeader(sessionSnapshot: session, authService: service),
              throwsA(isA<AuthTokenUnavailableException>()));
        }
      }
    });

    test('snapshot refresh transient failure rejects an expired stored token', () async {
      final service = AuthService.forTesting(
        tokenGateway: _SnapshotAuthTokenGateway(onRefresh: () => throw StateError('temporary outage')),
        refreshDelay: (_) async {},
      );
      final snapshot = service.captureSessionSnapshot()!;
      SharedPreferencesUtil().authToken = _tokenWithExpiry(DateTime.now().subtract(const Duration(minutes: 1)));

      await expectLater(
        getAuthHeader(sessionSnapshot: snapshot, authService: service),
        throwsA(
          isA<AuthTokenUnavailableException>().having(
            (error) => error.result,
            'result',
            isA<AuthTokenTransientFailure>(),
          ),
        ),
      );
    });

    test('stale snapshot rejects before using its stored token', () async {
      final gateway = _SnapshotAuthTokenGateway();
      final service = AuthService.forTesting(tokenGateway: gateway, refreshDelay: (_) async {});
      final snapshot = service.captureSessionSnapshot()!;
      final storedToken = _tokenWithExpiry(DateTime.now().add(const Duration(hours: 1)));
      SharedPreferencesUtil().authToken = storedToken;
      gateway.uid = 'different-user';

      await expectLater(
        getAuthHeader(sessionSnapshot: snapshot, authService: service),
        throwsA(isA<AuthTokenUnavailableException>()),
      );
      expect(gateway.refreshCalls, 0);
    });

    test('_drainStreamedResponse suppresses exceptions from aborted streams before replaying', () async {
      var replayCount = 0;
      final service = AuthService.forTesting(tokenGateway: _TestAuthTokenGateway(), refreshDelay: (_) async {});

      final response = await refreshAndReplayAfter401(
        firstResponse: http.StreamedResponse(_abortedResponseBody(), HttpStatus.unauthorized),
        sentAuthorization: null,
        statusCode: (value) => value.statusCode,
        disposeUnauthorizedResponse: drainStreamedResponseForTesting,
        replay: () async {
          replayCount++;
          return http.StreamedResponse(const Stream<List<int>>.empty(), HttpStatus.ok);
        },
        expireTerminalSession: true,
        authService: service,
      );

      expect(response.statusCode, HttpStatus.ok);
      expect(replayCount, 1);
    });
  });

  group('streaming clock-skew detection', () {
    late HttpServer server;
    late HttpOverrides? previousHttpOverrides;
    var requestCount = 0;

    setUp(() async {
      previousHttpOverrides = HttpOverrides.current;
      HttpOverrides.global = null;
      requestCount = 0;
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      env.routeNextRequestTo('http://${server.address.host}:${server.port}/');
      server.listen((request) async {
        requestCount++;
        request.response.statusCode = HttpStatus.requestTimeout;
        request.response.headers.contentType = ContentType.json;
        request.response.write(
          jsonEncode({
            'error': 'clock_skew',
            'skew_seconds': 900,
            'server_time': '2026-07-31T02:30:45Z',
            'client_time': '2026-07-30T02:15:45Z',
          }),
        );
        await request.response.close();
      });
    });

    tearDown(() async {
      await server.close(force: true);
      HttpOverrides.global = previousHttpOverrides;
    });

    Future<ClockSkewEvent> nextClockSkewEvent() {
      ClockSkewDetector.instance.resetForTesting();
      return ClockSkewDetector.instance.onClockSkew.first.timeout(const Duration(seconds: 2));
    }

    test('typed streaming requests report clock skew before returning', () async {
      final url = '${env.requestBaseUrl}clock-skew';
      final eventFuture = nextClockSkewEvent();

      await expectLater(
        makeStreamingApiCall(url: url).toList(),
        throwsA(isA<ChatStreamException>()),
      );
      final event = await eventFuture;

      expect(event.skewMinutes, 15);
      expect(requestCount, 1);
    });

    test('multipart streaming requests report clock skew before returning', () async {
      final file = File('${Directory.systemTemp.path}/omi-clock-skew-test.txt');
      await file.writeAsString('test');
      addTearDown(() => file.delete().ignore());
      final url = '${env.requestBaseUrl}clock-skew';
      final eventFuture = nextClockSkewEvent();

      await expectLater(
        makeMultipartStreamingApiCall(url: url, files: [file]).toList(),
        throwsA(isA<ChatStreamException>()),
      );
      final event = await eventFuture;

      expect(event.skewMinutes, 15);
      expect(requestCount, 1);
    });
  });
}

String _tokenWithExpiry(DateTime expiry, {String account = 'snapshot-user'}) {
  final payload =
      base64Url.encode(utf8.encode(jsonEncode({'sub': account, 'exp': expiry.millisecondsSinceEpoch ~/ 1000})));
  return 'header.${base64Url.normalize(payload)}.signature';
}

Stream<List<int>> _abortedResponseBody() async* {
  yield [1, 2, 3];
  throw StateError('aborted response');
}

final class _TestAuthTokenGateway implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: 'test-user');

  @override
  Future<RefreshedAuthToken?> forceRefresh() async =>
      RefreshedAuthToken(token: 'fresh-token', expirationTime: DateTime.now().add(const Duration(hours: 1)));

  @override
  Future<void> signOut() async {}
}

final class _SnapshotAuthTokenGateway implements AuthTokenGateway {
  _SnapshotAuthTokenGateway({this.onRefresh});

  String uid = 'snapshot-user';
  final Future<RefreshedAuthToken?> Function()? onRefresh;
  int refreshCalls = 0;

  @override
  AuthUserSnapshot? get currentUser => AuthUserSnapshot(uid: uid);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    refreshCalls++;
    final refresh = onRefresh;
    if (refresh != null) return refresh();
    return RefreshedAuthToken(token: 'fresh-token', expirationTime: DateTime.now().add(const Duration(hours: 1)));
  }

  @override
  Future<void> signOut() async {}
}

class _TestEnvFields implements EnvFields {
  String _requestBaseUrl = '';

  void routeNextRequestTo(String baseUrl) {
    _requestBaseUrl = baseUrl;
  }

  String get requestBaseUrl => _requestBaseUrl;

  @override
  String? get apiBaseUrl => 'https://auth-not-required.invalid/';

  @override
  String? get googleClientId => null;

  @override
  String? get googleClientSecret => null;

  @override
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
