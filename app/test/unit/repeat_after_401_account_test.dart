// Owns one rule: a request is signed, sent and repeated only for the account that made it.
// Every kind of request runs over a real local server that answers the first try with 401.

import 'dart:convert';
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

String _token(String account, {String mark = 'saved', Duration life = const Duration(hours: 1)}) {
  final exp = DateTime.now().add(life).millisecondsSinceEpoch ~/ 1000;
  final payload = base64Url.encode(utf8.encode(jsonEncode({'sub': account, 'exp': exp, 'mark': mark})));
  return 'header.$payload.signature';
}

String _describe(String? token) {
  final payload = (token ?? '').split('.')[1];
  final claims = jsonDecode(utf8.decode(base64Url.decode(base64Url.normalize(payload)))) as Map;
  return '${claims['sub']}/${claims['mark']}';
}

final class _Accounts implements AuthTokenGateway {
  String uid = 'first';
  Object? refreshError;
  void Function()? duringRefresh, duringSignOut;
  Duration freshLife = const Duration(hours: 1);
  int signOuts = 0;

  @override
  AuthUserSnapshot? get currentUser => AuthUserSnapshot(uid: uid);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    final account = uid;
    duringRefresh?.call();
    if (refreshError case final error?) throw error;
    return RefreshedAuthToken(
      token: _token(account, mark: 'fresh', life: freshLife),
      expirationTime: DateTime.now().add(freshLife),
    );
  }

  @override
  Future<void> signOut() async {
    signOuts++;
    duringSignOut?.call();
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late HttpServer server;
  late _Accounts accounts;
  late File upload;
  late String url;
  void Function()? onFirstTry;
  int? deletedOnTry;
  void Function()? onDeleted;
  final signers = <String>[];
  final local = _LocalServer();

  setUpAll(() => Env.init(local));

  setUp(() async {
    HttpOverrides.global = null;
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    accounts = _Accounts();
    AuthService.installLocalHarnessTokenGateway(accounts);
    AuthService.instance.markAuthenticatedUser('first');
    SharedPreferencesUtil().authToken = _token('first');
    signers.clear();
    onFirstTry = null;
    deletedOnTry = null;
    onDeleted = null;
    upload = File('${Directory.systemTemp.path}/omi-repeat-401-$pid.wav')..writeAsBytesSync([1, 2, 3]);
    addTearDown(upload.deleteSync);
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      await request.drain<void>();
      signers.add(_describe(request.headers.value('authorization')));
      if (signers.length == deletedOnTry) {
        onDeleted?.call();
        request.response.statusCode = HttpStatus.forbidden;
        request.response.write('{"detail": {"code": "$accountDeletionInProgressCode", "status": "running"}}');
      } else if (signers.length == 1) {
        onFirstTry?.call();
        request.response.statusCode = HttpStatus.unauthorized;
      } else {
        request.response.write('data: done\n\n');
      }
      await request.response.close();
    });
    url = 'http://${server.address.host}:${server.port}/v1/anything';
    local.apiBaseUrl = 'http://${server.address.host}:${server.port}/';
  });

  tearDown(() => server.close(force: true));

  Future<void> quietly(Future<Object?> request) async {
    try {
      await request;
    } catch (_) {
      // A refused repeat ends as a 401 or a sign-in error, by kind of request. The server's record is the check.
    }
  }

  final kinds = <String, Future<Object?> Function()>{
    'a plain request': () => makeApiCall(url: url, headers: {}, body: '{}', method: 'POST'),
    'a request with its own transport': () => executeApi<String>(
          request: ApiRequest(url: url, method: 'POST', body: '{}'),
          execution: ApiExecutionSeams(
            auth: AuthService.instance,
            headers: (request) => buildHeaders(requireAuthCheck: true, url: request.url, method: request.method),
            transport: (request) => http.post(Uri.parse(request.url), headers: request.headers, body: request.body),
          ),
          decode: (body) => body,
        ),
    'a raw request': () => makeRawApiCall(url: url, method: 'POST', body: '{}'),
    'an upload': () => makeMultipartApiCall(url: url, files: [upload]),
    'an upload outside the pool': () => makeMultipartApiCallUnpooled(url: url, files: [upload]),
    'a streamed question': () => makeStreamingApiCall(url: url, body: '{}').toList(),
    'a streamed voice question': () => makeMultipartStreamingApiCall(url: url, files: [upload]).toList(),
  };

  void switchAccount() {
    accounts.uid = 'second';
    AuthService.instance.markAuthenticatedUser('second');
    SharedPreferencesUtil().authToken = _token('second');
  }

  for (final MapEntry(key: kind, value: send) in kinds.entries) {
    test('$kind is repeated for the same account', () async {
      await quietly(send());
      expect(signers, ['first/saved', 'first/fresh']);
    });

    test('$kind is not repeated once another account is signed in', () async {
      onFirstTry = switchAccount;
      await quietly(send());
      expect(signers, ['first/saved']);
      expect(accounts.signOuts, 0);
    });

    test('$kind is not repeated when the account changes during the token refresh', () async {
      accounts.duringRefresh = switchAccount;
      await quietly(send());
      expect(signers, ['first/saved']);
      expect(accounts.signOuts, 0);
    });
  }

  for (final MapEntry(key: kind, value: send) in kinds.entries.where((kind) => !kind.key.contains('streamed'))) {
    for (final attempt in [1, 2]) {
      final which = attempt == 1 ? 'first try' : 'repeat';
      test('$kind whose $which finds its account deleted signs that account out', () async {
        deletedOnTry = attempt;
        await quietly(send());
        expect(signers, hasLength(attempt));
        expect(accounts.signOuts, 1);
      });

      test('$kind whose $which finds its account deleted leaves the next account signed in', () async {
        deletedOnTry = attempt;
        onDeleted = switchAccount;
        await quietly(send());
        expect(signers, hasLength(attempt));
        expect(accounts.signOuts, 0);
        expect(_describe(SharedPreferencesUtil().authToken), 'second/saved');
      });
    }
  }

  for (final MapEntry(key: kind, value: send) in kinds.entries) {
    test('$kind whose account cannot renew its token leaves an account that signs in during the sign-out alone',
        () async {
      SharedPreferencesUtil().authToken = '';
      accounts
        ..refreshError = FirebaseAuthException(code: 'user-disabled')
        ..duringSignOut = switchAccount;
      await quietly(send());
      expect(signers, isEmpty);
      expect(accounts.signOuts, 1);
      expect(_describe(SharedPreferencesUtil().authToken), 'second/saved');
      expect(AuthService.instance.captureSessionSnapshot(expectedUid: 'second'), isNotNull);
    });
  }

  // Firebase has the next account and its token is saved, but its sign-in event has not run yet, and the
  // refresh fails on a bad network: nothing but the uid tells the two accounts apart.
  void switchWhileRefreshFails() {
    accounts
      ..uid = 'second'
      ..duringRefresh = null
      ..refreshError = StateError('offline');
    SharedPreferencesUtil()
      ..authToken = _token('second')
      ..tokenExpirationTime = DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch;
  }

  // Close enough to its end to be renewed first, but still accepted if the renewal fails.
  const nearlyOver = Duration(minutes: 2);

  for (final MapEntry(key: kind, value: send) in kinds.entries) {
    for (final fails in [false, true]) {
      test('$kind is not sent when the account changes while its first token is fetched${fails ? ' offline' : ''}',
          () async {
        SharedPreferencesUtil().authToken = _token('first', life: nearlyOver);
        accounts.duringRefresh = fails ? switchWhileRefreshFails : switchAccount;
        await quietly(send());
        expect(signers, isEmpty);
        expect(_describe(SharedPreferencesUtil().authToken), 'second/saved');
      });

      test('$kind is not repeated when the account changes while the repeat is signed${fails ? ' offline' : ''}',
          () async {
        accounts
          ..freshLife = nearlyOver
          ..duringRefresh = () => accounts.duringRefresh = fails ? switchWhileRefreshFails : switchAccount;
        await quietly(send());
        expect(signers, ['first/saved']);
        expect(accounts.signOuts, 0);
        expect(_describe(SharedPreferencesUtil().authToken), 'second/saved');
      });
    }
  }

  test('a saved token of the previous account is replaced before the first try', () async {
    accounts.uid = 'second';
    AuthService.instance.markAuthenticatedUser('second');
    await quietly(makeApiCall(url: url, headers: {}, body: '', method: 'GET'));
    expect(signers.first, 'second/fresh');
  });

  for (final bound in [false, true]) {
    test('a saved token of the previous account is not used offline${bound ? ' by a session-bound request' : ''}',
        () async {
      accounts
        ..uid = 'second'
        ..refreshError = StateError('offline');
      final service = AuthService.forTesting(tokenGateway: accounts, refreshDelay: (_) async {});
      final session = service.captureSessionSnapshot();
      expect(session, isNotNull);
      SharedPreferencesUtil().authToken = _token('first');
      SharedPreferencesUtil().tokenExpirationTime = DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch;
      await expectLater(
        getAuthHeader(authService: service, sessionSnapshot: bound ? session : null),
        throwsA(isA<AuthTokenUnavailableException>()),
      );
    });
  }
}

class _LocalServer implements EnvFields {
  @override
  String apiBaseUrl = '';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}
