// Owns one rule: a request to delete an account is signed, sent and repeated only for the account that made it, and a
// late answer changes nothing for the account signed in by then. Runs the app's two requests against a local server.

import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

String _token(String account, [String mark = 'saved']) {
  final exp = DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch ~/ 1000;
  return 'header.${base64Url.encode(utf8.encode(jsonEncode({'sub': account, 'exp': exp, 'mark': mark})))}.signature';
}

String _describe(String? token) {
  final claims = jsonDecode(utf8.decode(base64Url.decode(base64Url.normalize((token ?? '').split('.')[1])))) as Map;
  return '${claims['sub']}/${claims['mark']}';
}

final class _Accounts implements AuthTokenGateway {
  String uid = 'first';
  bool offline = false;
  void Function()? duringRefresh;
  int signOuts = 0;

  @override
  AuthUserSnapshot? get currentUser => AuthUserSnapshot(uid: uid);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    final account = uid;
    duringRefresh?.call();
    if (offline) throw StateError('offline');
    return RefreshedAuthToken(
        token: _token(account, 'fresh'), expirationTime: DateTime.now().add(const Duration(hours: 1)));
  }

  @override
  Future<void> signOut() async => signOuts++;
}

class _Local implements EnvFields {
  @override
  String apiBaseUrl = '';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late HttpServer server;
  late _Accounts accounts;
  final local = _Local();
  final signers = <String>[];
  // What the server does with the first and with every later try.
  late List<int> answers;
  void Function()? beforeAnswer;
  setUpAll(() => Env.init(local));

  setUp(() async {
    HttpOverrides.global = null;
    SharedPreferences.setMockInitialValues({'uid': 'first'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    accounts = _Accounts();
    AuthService.installLocalHarnessTokenGateway(accounts);
    AuthService.instance.markAuthenticatedUser('first');
    SharedPreferencesUtil().authToken = _token('first');
    signers.clear();
    answers = [200];
    beforeAnswer = null;
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      await request.drain<void>();
      expect(request.uri.path, '/v1/users/delete-account');
      signers.add('${request.method} ${_describe(request.headers.value('authorization'))}');
      beforeAnswer?.call();
      final status = answers.length > 1 ? answers.removeAt(0) : answers.single;
      request.response.statusCode = status;
      request.response.write(switch (status) {
        200 => '{"status":"ok","message":"","pending_deletion":false}',
        403 => '{"detail":{"code":"$accountDeletionInProgressCode","status":"running"}}',
        _ => '{}',
      });
      await request.response.close();
    });
    local.apiBaseUrl = 'http://${server.address.host}:${server.port}/';
  });
  tearDown(() => server.close(force: true));

  void signInSecond() {
    accounts.uid = 'second';
    AuthService.instance.markAuthenticatedUser('second');
    SharedPreferencesUtil()
      ..uid = 'second'
      ..authToken = _token('second');
  }

  void secondIsUntouched() {
    expect(accounts.signOuts, 0);
    expect(SharedPreferencesUtil().uid, 'second');
    expect(_describe(SharedPreferencesUtil().authToken), 'second/saved');
    expect(AuthService.instance.captureSessionSnapshot(expectedUid: 'second'), isNotNull);
  }

  for (final (which, ask) in <(String, Future<bool> Function())>[
    ('the first request', () => deleteAccount(reason: 'other')),
    (
      'the request to finish now',
      () async => switch (await AccountDeletionApi(baseUrl: local.apiBaseUrl).finishDeleting()) {
            ApiSuccess(:final data) => data,
            _ => false,
          }
    ),
  ]) {
    test('$which is repeated after a 401 for the same account', () async {
      answers = [401, 200];
      expect(await ask(), isTrue);
      expect(signers, ['DELETE first/saved', 'DELETE first/fresh']);
    });

    test('$which is not repeated for an account that signed in before the 401', () async {
      answers = [401, 200];
      beforeAnswer = signInSecond;
      expect(await ask(), isFalse);
      expect(signers, ['DELETE first/saved']);
      secondIsUntouched();
    });

    test('$which is not repeated for an account that signs in while the token is renewed', () async {
      answers = [401, 200];
      accounts.duringRefresh = signInSecond;
      expect(await ask(), isFalse);
      expect(signers, ['DELETE first/saved']);
      secondIsUntouched();
    });

    test('$which answered with "deletion in progress" signs only its own account out', () async {
      answers = [403];
      expect(await ask(), isFalse);
      expect(accounts.signOuts, 1);
    });

    test('$which answered late with "deletion in progress" leaves the next account signed in', () async {
      answers = [403];
      beforeAnswer = signInSecond;
      expect(await ask(), isFalse);
      expect(signers, hasLength(1));
      secondIsUntouched();
    });

    for (final offline in [false, true]) {
      test('$which never uses a saved token of another account${offline ? ', also offline' : ''}', () async {
        // Firebase has the second account already, the saved token is still the first one's.
        accounts
          ..uid = 'second'
          ..offline = offline;
        AuthService.instance.markAuthenticatedUser('second');
        SharedPreferencesUtil().tokenExpirationTime =
            DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch;
        final uid = accountToDelete().uid;
        expect(uid, 'second');
        expect(await ask(), !offline);
        expect(signers, offline ? isEmpty : ['DELETE $uid/fresh']);
      });
    }
  }
}
